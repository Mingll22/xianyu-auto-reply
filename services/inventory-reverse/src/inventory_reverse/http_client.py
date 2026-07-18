from __future__ import annotations

import json
import random
import time
from typing import Any

import requests

from inventory_reverse.auth import AuthService
from inventory_reverse.config import DEFAULT_BACKOFF_FACTOR, DEFAULT_MAX_RETRIES, DEFAULT_TIMEOUT
from inventory_reverse.repository import DatabaseRepository


RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class RequestFailed(RuntimeError):
    pass


class RetryingHttpClient:
    def __init__(
        self,
        auth_service: AuthService,
        repository: DatabaseRepository,
        *,
        max_retries: int = DEFAULT_MAX_RETRIES,
        timeout: int = DEFAULT_TIMEOUT,
        backoff_factor: float = DEFAULT_BACKOFF_FACTOR,
    ) -> None:
        self.auth_service = auth_service
        self.repository = repository
        self.max_retries = max_retries
        self.timeout = timeout
        self.backoff_factor = backoff_factor

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        data: Any = None,
        json_data: dict[str, Any] | None = None,
        run_id: int | None = None,
        allow_reauth: bool = True,
        phase: str | None = None,
    ) -> requests.Response:
        last_error: Exception | None = None
        reauthed = False

        for attempt in range(self.max_retries + 1):
            session = self.auth_service.get_session()
            started = time.monotonic()
            try:
                payload = data
                merged_headers = dict(headers or {})
                if json_data is not None:
                    payload = json.dumps(json_data, ensure_ascii=False, separators=(",", ":"))
                    merged_headers.setdefault("Content-Type", "application/json; charset=UTF-8")

                response = session.request(
                    method=method.upper(),
                    url=url,
                    headers=merged_headers or None,
                    params=params,
                    data=payload,
                    timeout=self.timeout,
                    allow_redirects=False,
                )
                duration_ms = int((time.monotonic() - started) * 1000)

                if self._is_auth_failure(response):
                    if allow_reauth and not reauthed:
                        self.repository.log_request(
                            method=method,
                            url=url,
                            success=False,
                            retry_count=attempt,
                            phase=phase,
                            status_code=response.status_code,
                            duration_ms=duration_ms,
                            error_summary="auth expired; relogin once",
                            response_preview=response.text[:300],
                            run_id=run_id,
                        )
                        self.auth_service.relogin(run_id=run_id)
                        reauthed = True
                        continue
                    raise RequestFailed(f"登录失效且重新登录失败: {response.status_code}")

                if response.status_code in RETRYABLE_STATUS_CODES:
                    if attempt < self.max_retries:
                        self._sleep_backoff(attempt)
                        continue
                    raise RequestFailed(f"请求失败，状态码 {response.status_code}")

                response.raise_for_status()
                self.repository.log_request(
                    method=method,
                    url=url,
                    success=True,
                    retry_count=attempt,
                    phase=phase,
                    status_code=response.status_code,
                    duration_ms=duration_ms,
                    response_preview=response.text[:300],
                    run_id=run_id,
                )
                return response
            except (requests.RequestException, RequestFailed) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    self._sleep_backoff(attempt)
                    continue
                self.repository.log_request(
                    method=method,
                    url=url,
                    success=False,
                    retry_count=attempt,
                    phase=phase,
                    status_code=getattr(getattr(exc, "response", None), "status_code", None),
                    error_summary=str(exc)[:500],
                    response_preview=getattr(getattr(exc, "response", None), "text", "")[:300],
                    run_id=run_id,
                )
                raise RequestFailed(str(exc)) from exc

        raise RequestFailed(str(last_error or "unknown error"))

    def _sleep_backoff(self, attempt: int) -> None:
        base = self.backoff_factor * (2**attempt)
        time.sleep(base + random.uniform(0, 0.35))

    def _is_auth_failure(self, response: requests.Response) -> bool:
        if response.status_code in {401, 403}:
            return True
        location = (response.headers.get("Location") or "").lower()
        if response.status_code in {301, 302, 303, 307, 308} and "login" in location:
            return True
        body = response.text[:800].lower()
        return "ngplogin" in body or "userlogin.gspx" in body

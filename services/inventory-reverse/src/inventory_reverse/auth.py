from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import requests
from requests.cookies import RequestsCookieJar

from inventory_reverse.config import mask_secret, sanitize_text
from inventory_reverse.crypto import encrypt_login_fields
from inventory_reverse.repository import DatabaseRepository


LOGGER = logging.getLogger(__name__)

PASSPORT_ORIGIN = "https://passport.mygjp.com.cn"
PASSPORT_LOGIN_PAGE = (
    "https://passport.mygjp.com.cn/erp/ngploginNew"
    "?cssurl=aHR0cHM6Ly93d3cubXlnanAuY29tLmNuL2xvZ2luTmV3RmlsZS9pZnJhbWVMb2dpbi5jc3M="
)
ERRORCOUNT_URL = "https://passport.mygjp.com.cn/errorcount/get"
CHECK_BROWSER_LOGIN_URL = "https://passport.mygjp.com.cn/pcBinding/checkBrowserLogin"
NGP_LOGIN_URL = "https://passport.mygjp.com.cn/api/ngpLogin"

BUSINESS_ORIGIN = "https://bfuned5main.wsgjp.com.cn"
BUSINESS_MAIN_URL = "https://bfuned5main.wsgjp.com.cn/Main.gspx"
CATEGORY_URL = (
    "https://bfuned5main.wsgjp.com.cn/Selector/PTypeSelector.gspx"
    "?SelectClass=True&SelectAll=True"
)
PRICE_MANAGE_URL = "https://bfuned5main.wsgjp.com.cn/Assistant/PriceManage.gspx"
CUSTOM_FIELDS_SCRIPT_URL = "https://bfuned5main.wsgjp.com.cn/CustomFields/CustomFieldsScript.gspx"
CUSTOM_FIELDS_REFERER = "https://bfuned5main.wsgjp.com.cn/Beefun/DouDianSDKPage.gspx"
PAGER_URL = (
    "https://bfuned5main.wsgjp.com.cn/Carpa.Web/"
    "Carpa.Web.Script.DataService.ajax/GetPagerData"
)
DEFAULT_DEVICE_ID = (
    "3THUUS6APC6FLR5T3FIP2FWFKQDZ25DVHUZ4AMEZQBVCBGKMQUXYJQ4PNUKPJJ4OCRD5ZE333EMMTYZ2FXNHGUOMQ4"
)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/149.0.0.0 Safari/537.36"
)


class AuthenticationError(RuntimeError):
    pass


class AuthService:
    def __init__(self, repository: DatabaseRepository) -> None:
        self.repository = repository
        self._session: requests.Session | None = None
        self._lock = threading.RLock()

    def get_session(self) -> requests.Session:
        with self._lock:
            if self._session is None:
                self._session = self.login()
            return self._session

    def login(self, run_id: int | None = None) -> requests.Session:
        return self._perform_login(run_id=run_id, persist_session=True)

    def relogin(self, run_id: int | None = None) -> requests.Session:
        with self._lock:
            self._session = None
            return self.login(run_id=run_id)

    def test_login(self, run_id: int | None = None) -> dict[str, Any]:
        session = self._perform_login(run_id=run_id, persist_session=True)
        masked_session_id = mask_secret(_get_cookie_value(session.cookies, "ASP.NET_SessionId", BUSINESS_ORIGIN))
        auth_status = self.repository.auth_status()
        return {
            "success": True,
            "last_login_at": auth_status.get("last_login_at"),
            "masked_session_id": masked_session_id,
            "message": "登录验证成功",
        }

    def _perform_login(self, run_id: int | None, persist_session: bool) -> requests.Session:
        settings = self.repository.get_settings()
        company_name = str(settings.get("company_name", "")).strip()
        username_plain = str(settings.get("username_plain", "")).strip()
        password_plain = str(settings.get("password_plain", ""))

        if not company_name or not username_plain or not password_plain:
            raise AuthenticationError("登录配置不完整，请先在 /settings 配置 company_name、username 和 password")

        session = requests.Session()
        encrypted_username, encrypted_password = encrypt_login_fields(username_plain, password_plain)

        try:
            self._init_session_cookies(session, encrypted_username, company_name, run_id=run_id)
            self._check_browser_login(session, username_plain, company_name, run_id=run_id)
            login_data = self._ngp_login(
                session,
                encrypted_username,
                encrypted_password,
                company_name,
                run_id=run_id,
            )
            exchange_response = self._exchange_business_cookie(
                session,
                login_data["loginUrl"],
                login_data["arguments"],
                run_id=run_id,
            )

            aspnet_session_id = _get_cookie_value(session.cookies, "ASP.NET_SessionId", BUSINESS_ORIGIN)
            acw_tc = _get_cookie_value(session.cookies, "acw_tc", BUSINESS_ORIGIN)
            LOGGER.info(
                "login success cookies=%s aspnet=%s acw_tc=%s",
                sorted(set(session.cookies.keys())),
                mask_secret(aspnet_session_id),
                mask_secret(acw_tc),
            )
            if not aspnet_session_id:
                raise AuthenticationError("登录成功后没有拿到 ASP.NET_SessionId")

            self._follow_business_redirect(session, exchange_response, run_id=run_id)
            self.verify_category_request(session, run_id=run_id)
            self.repository.save_auth_status(
                success=True,
                masked_session_id=mask_secret(aspnet_session_id),
                error_message="",
            )
            if persist_session:
                self._session = session
            return session
        except Exception as exc:
            self.repository.save_auth_status(success=False, error_message=str(exc))
            raise

    def verify_category_request(self, session: requests.Session | None = None, run_id: int | None = None) -> None:
        active_session = session or self.get_session()
        started = time.monotonic()
        response: requests.Response | None = None
        try:
            response = active_session.get(
                CATEGORY_URL,
                headers=build_business_ajax_headers(),
                timeout=30,
                allow_redirects=False,
            )
            self._log_phase(
                run_id=run_id,
                phase="verify_category_request",
                method="GET",
                url=CATEGORY_URL,
                response=response,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        except requests.RequestException as exc:
            self._log_phase(
                run_id=run_id,
                phase="verify_category_request",
                method="GET",
                url=CATEGORY_URL,
                duration_ms=int((time.monotonic() - started) * 1000),
                error_message=str(exc),
            )
            raise AuthenticationError(f"分类接口验证请求失败: {sanitize_text(str(exc))}") from exc
        if response is None or _is_login_failure(response):
            raise AuthenticationError("分类接口验证失败，当前会话未登录")

    def _init_session_cookies(
        self,
        session: requests.Session,
        encrypted_username: str,
        company_name: str,
        *,
        run_id: int | None = None,
    ) -> None:
        try:
            session.get(PASSPORT_LOGIN_PAGE, headers={"User-Agent": USER_AGENT}, timeout=15)
        except requests.RequestException as exc:
            LOGGER.warning("fetch login page failed: %s", exc)

        payload = {
            "productId": 88,
            "companyName": company_name,
            "userName": encrypted_username,
        }
        started = time.monotonic()
        try:
            response = session.post(
                ERRORCOUNT_URL,
                headers=build_passport_ajax_headers(),
                data=compact_json(payload),
                timeout=20,
                allow_redirects=False,
            )
            self._log_phase(
                run_id=run_id,
                phase="errorcount/get",
                method="POST",
                url=ERRORCOUNT_URL,
                response=response,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        except requests.RequestException as exc:
            self._log_phase(
                run_id=run_id,
                phase="errorcount/get",
                method="POST",
                url=ERRORCOUNT_URL,
                duration_ms=int((time.monotonic() - started) * 1000),
                error_message=str(exc),
            )
            LOGGER.warning("errorcount/get failed: %s", exc)

    def _check_browser_login(
        self,
        session: requests.Session,
        username_plain: str,
        company_name: str,
        *,
        run_id: int | None = None,
    ) -> None:
        payload = {
            "companyName": company_name,
            "username": username_plain,
        }
        started = time.monotonic()
        try:
            response = session.post(
                CHECK_BROWSER_LOGIN_URL,
                headers=build_passport_ajax_headers(),
                data=compact_json(payload),
                timeout=20,
                allow_redirects=False,
            )
            self._log_phase(
                run_id=run_id,
                phase="checkBrowserLogin",
                method="POST",
                url=CHECK_BROWSER_LOGIN_URL,
                response=response,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            body = response.text.strip()
            if body and any(keyword in body for keyword in ("客户端", "绑定", "pcBinding", "secondary")):
                LOGGER.info("checkBrowserLogin response=%s", sanitize_text(body))
        except requests.RequestException as exc:
            self._log_phase(
                run_id=run_id,
                phase="checkBrowserLogin",
                method="POST",
                url=CHECK_BROWSER_LOGIN_URL,
                duration_ms=int((time.monotonic() - started) * 1000),
                error_message=str(exc),
            )
            LOGGER.warning("checkBrowserLogin failed: %s", exc)

    def _ngp_login(
        self,
        session: requests.Session,
        encrypted_username: str,
        encrypted_password: str,
        company_name: str,
        *,
        run_id: int | None = None,
    ) -> dict[str, Any]:
        payload = {
            "userName": encrypted_username,
            "password": encrypted_password,
            "companyName": company_name,
            "validateCode": "",
            "validateId": "",
            "deviceId": DEFAULT_DEVICE_ID,
            "https": True,
            "loginType": None,
        }
        if ati := _get_cookie_value(session.cookies, "_ati"):
            payload["ati"] = ati
        if pati := _get_cookie_value(session.cookies, "pati"):
            payload["pati"] = pati

        started = time.monotonic()
        response = session.post(
            NGP_LOGIN_URL,
            headers=build_passport_ajax_headers(),
            data=compact_json(payload),
            timeout=30,
            allow_redirects=False,
        )
        self._log_phase(
            run_id=run_id,
            phase="ngpLogin",
            method="POST",
            url=NGP_LOGIN_URL,
            response=response,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        response.raise_for_status()

        result = response.json()
        if str(result.get("code")) != "200":
            raise AuthenticationError(f"ngpLogin failed: {sanitize_text(str(result), limit=300)}")

        data = result.get("data") or {}
        if data.get("needSecondaryVerification"):
            raise AuthenticationError("需要二次验证，程序不会绕过该校验")
        if data.get("risk") not in (None, "", "0", 0):
            raise AuthenticationError("触发风险校验，程序不会绕过该校验")
        if not data.get("loginUrl") or not isinstance(data.get("arguments"), dict):
            raise AuthenticationError("ngpLogin 没有返回有效的 loginUrl/arguments")
        return data

    def _exchange_business_cookie(
        self,
        session: requests.Session,
        login_url: str,
        arguments: dict[str, Any],
        *,
        run_id: int | None = None,
    ) -> requests.Response:
        started = time.monotonic()
        response = session.post(
            login_url,
            headers=build_business_form_headers(),
            data=arguments,
            timeout=30,
            allow_redirects=False,
        )
        self._log_phase(
            run_id=run_id,
            phase="UserLogin.gspx",
            method="POST",
            url=login_url,
            response=response,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        if response.status_code not in {200, 302}:
            raise AuthenticationError(f"UserLogin.gspx 状态异常: {response.status_code}")
        return response

    def _follow_business_redirect(
        self,
        session: requests.Session,
        response: requests.Response,
        *,
        run_id: int | None = None,
    ) -> None:
        location = response.headers.get("Location")
        if not location:
            return
        next_url = location if location.startswith("http") else BUSINESS_ORIGIN + location
        started = time.monotonic()
        try:
            follow_response = session.get(
                next_url,
                headers={
                    "Accept": build_business_form_headers()["Accept"],
                    "Accept-Language": "en,zh-TW;q=0.9,zh;q=0.8",
                    "Referer": BUSINESS_ORIGIN + "/UserLogin.gspx",
                    "User-Agent": USER_AGENT,
                },
                timeout=30,
                allow_redirects=True,
            )
            self._log_phase(
                run_id=run_id,
                phase="follow_business_redirect",
                method="GET",
                url=next_url,
                response=follow_response,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        except requests.RequestException as exc:
            self._log_phase(
                run_id=run_id,
                phase="follow_business_redirect",
                method="GET",
                url=next_url,
                duration_ms=int((time.monotonic() - started) * 1000),
                error_message=str(exc),
            )
            LOGGER.warning("follow business redirect failed: %s", exc)

    def _log_phase(
        self,
        *,
        run_id: int | None,
        phase: str,
        method: str,
        url: str,
        duration_ms: int,
        response: requests.Response | None = None,
        error_message: str = "",
    ) -> None:
        self.repository.log_request(
            run_id=run_id,
            phase=phase,
            method=method,
            url=url,
            success=not error_message and response is not None and response.ok,
            retry_count=0,
            status_code=response.status_code if response is not None else None,
            duration_ms=duration_ms,
            error_summary=error_message,
            response_preview=response.text[:300] if response is not None else "",
        )


def build_passport_ajax_headers() -> dict[str, str]:
    return {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "en,zh-TW;q=0.9,zh;q=0.8",
        "Connection": "keep-alive",
        "Content-Type": "application/json",
        "Origin": PASSPORT_ORIGIN,
        "Referer": PASSPORT_LOGIN_PAGE,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": USER_AGENT,
        "X-Requested-With": "XMLHttpRequest",
        "sec-ch-ua": '"Google Chrome";v="149", "Chromium";v="149", "Not)A;Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }


def build_business_form_headers() -> dict[str, str]:
    return {
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,image/apng,*/*;q=0.8,"
            "application/signed-exchange;v=b3;q=0.7"
        ),
        "Accept-Language": "en,zh-TW;q=0.9,zh;q=0.8",
        "Cache-Control": "max-age=0",
        "Connection": "keep-alive",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": PASSPORT_ORIGIN,
        "Referer": PASSPORT_ORIGIN + "/",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "cross-site",
        "Upgrade-Insecure-Requests": "1",
        "User-Agent": USER_AGENT,
        "sec-ch-ua": '"Google Chrome";v="149", "Chromium";v="149", "Not)A;Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }


def build_business_ajax_headers() -> dict[str, str]:
    return {
        "Accept": "*/*",
        "Accept-Language": "en,zh-TW;q=0.9,zh;q=0.8",
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "Referer": BUSINESS_MAIN_URL,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "User-Agent": USER_AGENT,
        "X-CarpaAjax": "Delta=true,ClientHeight=377,ClientWidth=672,WindowWidth=2048,WindowHeight=1111",
        "bx-v": "2.5.11",
        "sec-ch-ua": '"Google Chrome";v="149", "Chromium";v="149", "Not)A;Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }


def build_business_page_headers() -> dict[str, str]:
    headers = build_business_ajax_headers()
    headers.update(
        {
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": BUSINESS_ORIGIN,
        }
    )
    return headers


def build_business_script_headers() -> dict[str, str]:
    headers = build_business_ajax_headers()
    headers.update(
        {
            "Referer": CUSTOM_FIELDS_REFERER,
            "Sec-Fetch-Dest": "script",
            "Sec-Fetch-Mode": "no-cors",
        }
    )
    return headers


def compact_json(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _get_cookie_value(
    cookie_jar: RequestsCookieJar,
    name: str,
    domain_hint: str | None = None,
) -> str | None:
    domain_host = domain_hint.replace("https://", "").replace("http://", "") if domain_hint else None
    candidates: list[str] = []
    for cookie in cookie_jar:
        if cookie.name != name:
            continue
        cookie_domain = (cookie.domain or "").lstrip(".")
        if domain_host and cookie_domain and domain_host.endswith(cookie_domain):
            candidates.append(cookie.value)
        elif not domain_hint:
            candidates.append(cookie.value)
    if candidates:
        return candidates[-1]
    try:
        return cookie_jar.get(name)
    except Exception:
        return None


def _is_login_failure(response: requests.Response) -> bool:
    if response.status_code in {401, 403}:
        return True
    location = (response.headers.get("Location") or "").lower()
    if response.status_code in {301, 302, 303, 307, 308} and "login" in location:
        return True
    body = response.text[:800].lower()
    return "ngplogin" in body or "userlogin.gspx" in body

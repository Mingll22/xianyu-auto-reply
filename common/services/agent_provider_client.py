"""Bounded OpenAI-compatible Provider client used by health checks and Runtime.

Only parsed protocol data required by the caller is returned.  Provider error
bodies, prompts, credentials and reasoning content are deliberately kept out
of logs and persistence.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import aiohttp

from common.services.ai_provider_service import build_openai_url


@dataclass(frozen=True)
class ProviderClientResult:
    message: dict[str, Any]
    usage: dict[str, Any]
    http_status: int | None
    error_code: str | None
    started_at: datetime
    latency_ms: int


_DSML_TOOL_BLOCK = re.compile(r"<｜｜DSML｜｜tool_calls>(?P<body>.*?)</｜｜DSML｜｜tool_calls>", re.S)
_DSML_INVOKE = re.compile(r"<｜｜DSML｜｜invoke\s+name=\"(?P<name>[A-Za-z0-9_-]{1,64})\">(?P<body>.*?)</｜｜DSML｜｜invoke>", re.S)
_DSML_PARAMETER = re.compile(r"<｜｜DSML｜｜parameter\s+name=\"(?P<name>[A-Za-z0-9_-]{1,64})\"(?:\s+string=\"true\")?>(?P<value>.*?)</｜｜DSML｜｜parameter>", re.S)


def normalize_provider_message(message: dict[str, Any]) -> dict[str, Any]:
    """Convert a bounded textual DeepSeek tool envelope into protocol calls."""
    content = message.get("content")
    if message.get("tool_calls") or not isinstance(content, str):
        return message
    block = _DSML_TOOL_BLOCK.fullmatch(content.strip())
    if block is None:
        return message
    calls: list[dict[str, Any]] = []
    consumed = ""
    for index, match in enumerate(_DSML_INVOKE.finditer(block.group("body")), 1):
        consumed += match.group(0)
        arguments: dict[str, str] = {}
        parameter_body = match.group("body")
        parameter_consumed = ""
        for parameter in _DSML_PARAMETER.finditer(parameter_body):
            parameter_consumed += parameter.group(0)
            arguments[parameter.group("name")] = parameter.group("value").strip()
        if re.sub(r"\s+", "", parameter_body.replace(parameter_consumed, "")):
            return message
        calls.append({
            "id": f"dsml-{index}",
            "type": "function",
            "function": {"name": match.group("name"), "arguments": json.dumps(arguments, ensure_ascii=False)},
        })
    if not calls or re.sub(r"\s+", "", block.group("body").replace(consumed, "")):
        return message
    return {**message, "content": "", "tool_calls": calls}


def _error_text(body: object) -> str:
    """Inspect a bounded error shape in memory without returning it to callers."""
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    if isinstance(error, dict):
        return " ".join(str(error.get(key, "")) for key in ("code", "type", "message")).casefold()
    return " ".join(str(body.get(key, "")) for key in ("code", "type", "message")).casefold()


def classify_provider_error(status: int | None, body: object = None) -> str:
    text = _error_text(body)
    if status in {401, 403}:
        return "provider_auth_failed"
    if status == 429:
        return "provider_rate_limited"
    if status == 404:
        return "provider_model_not_found" if "model" in text else "provider_endpoint_not_found"
    if status == 400:
        if "model" in text:
            return "provider_model_not_found"
        if any(token in text for token in ("tool", "function", "schema", "parameter", "json")):
            return "provider_schema_incompatible"
        return "provider_bad_request"
    if status is not None and status >= 500:
        return "provider_upstream_5xx"
    return "provider_request_failed"


class AgentProviderClient:
    """Shared, non-streaming client for credential probes and Agent calls."""

    @staticmethod
    def _timeout(seconds: int) -> aiohttp.ClientTimeout:
        total = min(max(int(seconds), 1), 120)
        return aiohttp.ClientTimeout(total=total, connect=min(total, 10), sock_read=total)

    @staticmethod
    def _headers(api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "Accept": "application/json"}

    async def probe_models(self, *, base_url: str, api_key: str, timeout_seconds: int) -> ProviderClientResult:
        return await self._request(
            method="GET", url=build_openai_url(base_url, "/models"), api_key=api_key,
            timeout_seconds=timeout_seconds, payload=None,
        )

    async def chat_completion(
        self, *, base_url: str, api_key: str, timeout_seconds: int, model: str,
        messages: list[dict[str, Any]], temperature: float, max_tokens: int,
        tools: list[dict[str, Any]] | None,
    ) -> ProviderClientResult:
        payload: dict[str, Any] = {
            "model": model, "messages": messages, "stream": False,
            "temperature": temperature, "max_tokens": max_tokens,
        }
        if tools:
            payload.update({"tools": tools, "tool_choice": "auto"})
        return await self._request(
            method="POST", url=build_openai_url(base_url, "/chat/completions"), api_key=api_key,
            timeout_seconds=timeout_seconds, payload=payload,
        )

    async def _request(
        self, *, method: str, url: str, api_key: str, timeout_seconds: int,
        payload: dict[str, Any] | None,
    ) -> ProviderClientResult:
        started_at = datetime.now(timezone.utc)
        timer = time.perf_counter()
        status: int | None = None
        try:
            async with aiohttp.ClientSession(timeout=self._timeout(timeout_seconds), trust_env=False) as client:
                async with client.request(method, url, headers=self._headers(api_key), json=payload) as response:
                    status = response.status
                    try:
                        body = await response.json(content_type=None)
                    except (aiohttp.ContentTypeError, ValueError):
                        body = None
                    latency = round((time.perf_counter() - timer) * 1000)
                    if not 200 <= status < 300:
                        return ProviderClientResult({}, {}, status, classify_provider_error(status, body), started_at, latency)
                    if not isinstance(body, dict):
                        return ProviderClientResult({}, {}, status, "provider_response_invalid", started_at, latency)
                    if method == "GET":
                        return ProviderClientResult({}, {}, status, None, started_at, latency)
                    choices = body.get("choices")
                    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                        return ProviderClientResult({}, {}, status, "provider_response_invalid", started_at, latency)
                    message = choices[0].get("message")
                    if not isinstance(message, dict):
                        return ProviderClientResult({}, {}, status, "provider_response_invalid", started_at, latency)
                    # Never permit hidden reasoning to reach messages, events, or storage.
                    safe_message = normalize_provider_message({key: value for key, value in message.items() if key in {"role", "content", "tool_calls"}})
                    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
                    return ProviderClientResult(safe_message, usage, status, None, started_at, latency)
        except asyncio.TimeoutError:
            return ProviderClientResult({}, {}, status, "provider_timeout", started_at, round((time.perf_counter() - timer) * 1000))
        except aiohttp.ClientError:
            return ProviderClientResult({}, {}, status, "provider_network_failed", started_at, round((time.perf_counter() - timer) * 1000))

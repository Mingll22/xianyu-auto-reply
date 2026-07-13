"""Safe router for user-owned, declarative product HTTP sources.

This is deliberately not a general HTTP tool.  The only callable operations
are the three ProductToolRegistry v1 capabilities and every outbound request
is re-validated after DNS resolution and each redirect hop.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import socket
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

import aiohttp
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import AgentDebugFixture, AgentProductSource, AgentUserSettings
from common.schemas.product_intelligence import CategoryOut, InternalProductFacts, ProductSearchInput
from common.services.product_intelligence_service import ProductIntelligenceError


SAFE_PRODUCT_FIELDS = frozenset({
    "product_id", "title", "brand", "model_or_sku", "category_id", "category_path",
    "specification", "image_available", "availability_state", "updated_at",
})
SAFE_CATEGORY_FIELDS = frozenset({"category_id", "name", "path", "parent_id", "level"})
PROTECTED_PRICE_FIELDS = frozenset({"cost_price", "wholesale_price", "recommended_retail_price", "minimum_sale_price"})
FORBIDDEN_FIELD_MARKERS = ("price", "cost", "profit", "margin", "supplier", "raw", "cookie", "token", "secret", "remark")
INPUT_KEYS = frozenset({"query", "brand", "category_id", "include_children", "limit", "offset", "product_id"})
AUTH_TYPES = frozenset({"none", "bearer_token_reference", "api_key_header_reference"})
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_PATH_TOKEN = re.compile(r"\{product_id\}")


class ProductSourceError(ProductIntelligenceError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _canonical(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).casefold())


def _contains_forbidden(value: object) -> bool:
    text = _canonical(value)
    return any(marker in text for marker in FORBIDDEN_FIELD_MARKERS)


def validate_endpoint_path(path: object, *, needs_product_id: bool = False) -> str:
    value = str(path or "").strip()
    parsed = urlsplit(value)
    if not value.startswith("/") or parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ProductSourceError("source_mapping_invalid")
    segments = [segment for segment in value.split("/") if segment]
    if any(segment in {".", ".."} or "%2e" in segment.casefold() for segment in segments):
        raise ProductSourceError("source_mapping_invalid")
    if needs_product_id != bool(_PATH_TOKEN.search(value)):
        raise ProductSourceError("source_mapping_invalid")
    if "{" in value.replace("{product_id}", "") or "}" in value.replace("{product_id}", ""):
        raise ProductSourceError("source_mapping_invalid")
    return value


def validate_source_mapping(parameter_mapping: object, response_mapping: object) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, Any]]]:
    parameters = parameter_mapping if isinstance(parameter_mapping, dict) else {}
    responses = response_mapping if isinstance(response_mapping, dict) else {}
    normalized_parameters: dict[str, dict[str, str]] = {}
    normalized_responses: dict[str, dict[str, Any]] = {}
    for capability in ("categories", "search", "detail"):
        raw_params = parameters.get(capability, {})
        if not isinstance(raw_params, dict):
            raise ProductSourceError("source_mapping_invalid")
        mapped: dict[str, str] = {}
        for source_key, target_key in raw_params.items():
            if source_key not in INPUT_KEYS or not isinstance(target_key, str) or not _PARAM.fullmatch(target_key):
                raise ProductSourceError("source_mapping_invalid")
            mapped[source_key] = target_key
        normalized_parameters[capability] = mapped
        raw_response = responses.get(capability, {})
        if not isinstance(raw_response, dict):
            raise ProductSourceError("source_mapping_invalid")
        fields = raw_response.get("fields", raw_response)
        if not isinstance(fields, dict):
            raise ProductSourceError("source_mapping_invalid")
        permitted = SAFE_CATEGORY_FIELDS if capability == "categories" else SAFE_PRODUCT_FIELDS
        safe_fields: dict[str, str] = {}
        for target, source_path in fields.items():
            if target not in permitted or _contains_forbidden(target) or not isinstance(source_path, str) or not source_path.strip() or _contains_forbidden(source_path):
                raise ProductSourceError("source_mapping_invalid")
            safe_fields[target] = source_path.strip()
        required = {"category_id", "name"} if capability == "categories" else ({"product_id", "title"})
        if not required.issubset(safe_fields):
            raise ProductSourceError("source_mapping_invalid")
        items_path = raw_response.get("items_path", "items")
        if not isinstance(items_path, str) or _contains_forbidden(items_path):
            raise ProductSourceError("source_mapping_invalid")
        normalized_responses[capability] = {"items_path": items_path, "fields": safe_fields}
    return normalized_parameters, normalized_responses


def validate_protected_price_mapping(value: object) -> dict[str, str]:
    mapping = value if isinstance(value, dict) else {}
    if not mapping:
        return {}
    unknown = set(mapping) - PROTECTED_PRICE_FIELDS
    if unknown or "cost_price" not in mapping:
        raise ProductSourceError("source_mapping_invalid")
    result: dict[str, str] = {}
    for target, path in mapping.items():
        if not isinstance(path, str) or not path.strip() or any(token in path.casefold() for token in ("raw", "secret", "token", "cookie")):
            raise ProductSourceError("source_mapping_invalid")
        result[target] = path.strip()
    return result


def source_config_hash(source: AgentProductSource) -> str:
    public = {
        "id": source.id, "version": source.version, "type": source.source_type,
        "base_url": source.base_url, "enabled": bool(source.enabled),
        "endpoints": [source.categories_endpoint, source.search_endpoint, source.detail_endpoint],
        "parameters": source.parameter_mapping_json, "responses": source.response_mapping_json,
        "protected_prices": getattr(source, "protected_price_mapping_json", {}) or {},
        "authentication_type": source.authentication_type, "timeout_seconds": source.timeout_seconds,
    }
    return hashlib.sha256(json.dumps(public, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class ProductSourceSnapshot:
    source_id: int
    version: int
    config_hash: str
    name: str


class SafeProductHttpClient:
    MAX_BODY_BYTES = 1_000_000
    MAX_REDIRECTS = 3

    def __init__(self, *, base_url: str, timeout_seconds: int, credential_reference: str | None, authentication_type: str):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = min(max(int(timeout_seconds), 1), 30)
        self.credential_reference = credential_reference
        self.authentication_type = authentication_type

    @staticmethod
    def _private_allowlist() -> set[str]:
        env = (os.getenv("APP_ENV") or os.getenv("ENVIRONMENT") or "").casefold()
        if env not in {"development", "dev", "test", "testing"}:
            return set()
        return {entry.strip().casefold() for entry in os.getenv("PRODUCT_SOURCE_DEV_ALLOWLIST", "").split(",") if entry.strip()}

    async def _validate_target(self, url: str) -> None:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ProductSourceError("source_not_allowed")
        host = parsed.hostname.rstrip(".").casefold()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        allowed = f"{host}:{port}" in self._private_allowlist()
        # Docker service aliases and localhost are never a client-side opt-out.
        try:
            infos = await asyncio.get_running_loop().run_in_executor(None, lambda: socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError:
            raise ProductSourceError("source_unavailable")
        addresses = {info[4][0] for info in infos}
        if not addresses:
            raise ProductSourceError("source_ssrf_blocked")
        for address in addresses:
            ip = ipaddress.ip_address(address)
            forbidden = ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved or (isinstance(ip, ipaddress.IPv6Address) and (ip.is_site_local or ip.is_link_local))
            if forbidden and not allowed:
                raise ProductSourceError("source_ssrf_blocked")

    def _headers(self) -> dict[str, str]:
        if self.authentication_type == "none":
            return {"Accept": "application/json"}
        secret = _credential_secret(self.credential_reference)
        if not secret:
            raise ProductSourceError("source_auth_failed")
        if self.authentication_type == "bearer_token_reference":
            return {"Accept": "application/json", "Authorization": f"Bearer {secret}"}
        if self.authentication_type == "api_key_header_reference":
            return {"Accept": "application/json", "X-API-Key": secret}
        raise ProductSourceError("source_auth_failed")

    async def get_json(self, path: str, params: dict[str, Any]) -> tuple[Any, int, int]:
        url = urljoin(self.base_url + "/", path.lstrip("/"))
        if urlsplit(url).netloc != urlsplit(self.base_url).netloc:
            raise ProductSourceError("source_not_allowed")
        headers = self._headers()
        started = time.perf_counter()
        timeout = aiohttp.ClientTimeout(total=self.timeout_seconds, connect=min(self.timeout_seconds, 5), sock_read=self.timeout_seconds)
        try:
            async with aiohttp.ClientSession(timeout=timeout, trust_env=False, raise_for_status=False) as client:
                for _ in range(self.MAX_REDIRECTS + 1):
                    await self._validate_target(url)
                    async with client.get(url, params=params, headers=headers, allow_redirects=False) as response:
                        if 300 <= response.status < 400:
                            location = response.headers.get("Location")
                            if not location:
                                raise ProductSourceError("source_unavailable")
                            url = urljoin(url, location)
                            continue
                        if response.status in {401, 403}:
                            raise ProductSourceError("source_auth_failed")
                        if response.status >= 400:
                            raise ProductSourceError("source_unavailable")
                        body = await response.content.read(self.MAX_BODY_BYTES + 1)
                        if len(body) > self.MAX_BODY_BYTES:
                            raise ProductSourceError("source_response_too_large")
                        try:
                            return json.loads(body), response.status, round((time.perf_counter() - started) * 1000)
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            raise ProductSourceError("source_schema_invalid")
                raise ProductSourceError("source_not_allowed")
        except asyncio.TimeoutError:
            raise ProductSourceError("source_timeout")
        except aiohttp.ClientError:
            raise ProductSourceError("source_unavailable")


def _credential_secret(reference: str | None) -> str | None:
    """Resolve only a deployment-owned opaque reference; never return it to API/UI."""
    if not reference:
        return None
    try:
        values = json.loads(os.getenv("PRODUCT_SOURCE_CREDENTIALS_JSON", "{}"))
    except json.JSONDecodeError:
        return None
    value = values.get(reference) if isinstance(values, dict) else None
    return value if isinstance(value, str) and value else None


def _walk_path(value: Any, path: str) -> Any:
    node = value
    for part in [piece for piece in path.split(".") if piece]:
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


class ProductSourceRouter:
    def __init__(self, session: AsyncSession, platform_user_id: int):
        self.session = session
        self.platform_user_id = platform_user_id
        self.source: AgentProductSource | None = None

    async def resolve(self) -> AgentProductSource:
        setting = (await self.session.execute(select(AgentUserSettings).where(AgentUserSettings.platform_user_id == self.platform_user_id))).scalar_one_or_none()
        if not setting or not setting.active_product_source_id:
            raise ProductSourceError("source_not_configured")
        source = (await self.session.execute(select(AgentProductSource).where(AgentProductSource.id == setting.active_product_source_id, AgentProductSource.platform_user_id == self.platform_user_id))).scalar_one_or_none()
        if source is None:
            raise ProductSourceError("source_not_configured")
        if not source.enabled:
            raise ProductSourceError("source_disabled")
        is_debug_fixture = source.source_type == "debug_fixture_v1"
        runtime_mode = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "production").casefold()
        if is_debug_fixture and runtime_mode not in {"development", "dev", "test", "testing"}:
            raise ProductSourceError("source_not_allowed")
        if source.source_type not in {"http_product_v1", "debug_fixture_v1"} or source.authentication_type not in AUTH_TYPES:
            raise ProductSourceError("source_not_allowed")
        validate_endpoint_path(source.categories_endpoint)
        validate_endpoint_path(source.search_endpoint)
        validate_endpoint_path(source.detail_endpoint, needs_product_id=True)
        validate_source_mapping(source.parameter_mapping_json, source.response_mapping_json)
        self.source = source
        return source

    async def snapshot(self) -> ProductSourceSnapshot | None:
        try:
            source = await self.resolve()
        except ProductSourceError:
            return None
        return ProductSourceSnapshot(source.id, source.version, source_config_hash(source), source.name)

    async def _request(self, capability: str, values: dict[str, Any]) -> tuple[Any, int, int]:
        source = self.source or await self.resolve()
        if source.source_type == "debug_fixture_v1":
            return await self._debug_fixture_request(source, capability, values)
        parameters, _ = validate_source_mapping(source.parameter_mapping_json, source.response_mapping_json)
        endpoint = {"categories": source.categories_endpoint, "search": source.search_endpoint, "detail": source.detail_endpoint}[capability]
        if capability == "detail":
            product_id = str(values.get("product_id") or "")
            endpoint = endpoint.replace("{product_id}", quote(product_id, safe=""))
        outbound = {
            target: ("true" if values[key] else "false") if isinstance(values[key], bool) else values[key]
            for key, target in parameters[capability].items()
            if key in values and values[key] is not None and key != "product_id"
        }
        return await SafeProductHttpClient(base_url=source.base_url, timeout_seconds=source.timeout_seconds, credential_reference=source.credential_reference, authentication_type=source.authentication_type).get_json(endpoint, outbound)

    async def _debug_fixture_request(self, source: AgentProductSource, capability: str, values: dict[str, Any]) -> tuple[Any, int, int]:
        """Return bounded synthetic data without opening a network connection.

        The source is usable only when an owner-scoped fixture relation exists;
        a copied source row or production runtime therefore fails closed.
        """
        runtime_mode = (os.getenv("ENVIRONMENT") or os.getenv("APP_ENV") or "production").casefold()
        if runtime_mode not in {"development", "dev", "test", "testing"}:
            raise ProductSourceError("source_not_allowed")
        fixture = (await self.session.execute(select(AgentDebugFixture).where(
            AgentDebugFixture.platform_user_id == self.platform_user_id,
            AgentDebugFixture.product_source_id == source.id,
        ))).scalar_one_or_none()
        if fixture is None:
            raise ProductSourceError("source_not_allowed")
        if fixture.mode == "timeout":
            raise ProductSourceError("source_timeout")
        if fixture.mode == "upstream_500":
            raise ProductSourceError("source_unavailable")
        if fixture.mode == "schema_invalid":
            return {"unexpected": "shape"}, 200, 1
        products = [
            {"id": "debug-racket-100", "title": "演示网球拍 控制型100", "brand": "演示品牌", "sku": "CONTROL-100", "category_id": "tennis", "category_path": "运动/网球", "specification": "100平方英寸，300克", "image": True, "availability": True, "updated_at": "2026-07-14T00:00:00Z", "internal": {"cost_fen": 10000}},
            {"id": "debug-racket-98", "title": "演示网球拍 旋转型98", "brand": "演示品牌", "sku": "SPIN-98", "category_id": "tennis", "category_path": "运动/网球", "specification": "98平方英寸，305克", "image": False, "availability": True, "updated_at": "2026-07-14T00:00:00Z", "internal": {"cost_fen": 12000}},
        ]
        if capability == "categories":
            return {"items": [{"id": "tennis", "name": "网球", "path": "运动/网球", "parent_id": "sports", "level": 2}, {"id": "accessory", "name": "运动配件", "path": "运动/配件", "parent_id": "sports", "level": 2}]}, 200, 1
        if capability == "search":
            query = str(values.get("query") or "").casefold().strip()
            rows = [row for row in products if not query or query in row["title"].casefold() or query in row["brand"].casefold() or "网球拍" in query]
            return {"items": rows[: min(max(int(values.get("limit") or 5), 1), 10)]}, 200, 1
        product_id = str(values.get("product_id") or "")
        row = next((item for item in products if item["id"] == product_id), None)
        return ({"data": row} if row else {"data": {}}, 200, 1)

    async def category_tree(self) -> list[CategoryOut]:
        raw, _, _ = await self._request("categories", {})
        _, mappings = validate_source_mapping((self.source or await self.resolve()).parameter_mapping_json, (self.source or await self.resolve()).response_mapping_json)
        entries = _walk_path(raw, mappings["categories"]["items_path"])
        if not isinstance(entries, list):
            raise ProductSourceError("source_schema_invalid")
        fields = mappings["categories"]["fields"]
        result: list[CategoryOut] = []
        for entry in entries[:200]:
            if not isinstance(entry, dict):
                continue
            data = {target: _walk_path(entry, path) for target, path in fields.items()}
            try:
                result.append(CategoryOut(id=str(data["category_id"]), type_id=str(data["category_id"]), name=str(data["name"]), path=data.get("path"), parent_id=data.get("parent_id"), level=int(data["level"]) if data.get("level") is not None else 1, children=[]))
            except (TypeError, ValueError):
                raise ProductSourceError("source_schema_invalid")
        return result

    async def search_page(self, payload: ProductSearchInput) -> tuple[list[InternalProductFacts], str]:
        raw, _, _ = await self._request("search", payload.model_dump())
        return await self._products_from("search", raw, payload.limit), "unknown"

    async def product(self, product_id: str) -> InternalProductFacts:
        raw, _, _ = await self._request("detail", {"product_id": product_id})
        rows = await self._products_from("detail", raw, 1)
        if not rows:
            raise ProductSourceError("source_schema_invalid")
        return rows[0]

    async def protected_price(self, product_id: str) -> dict[str, Any]:
        """Resolve only the server-side cost mapping; never return raw response."""
        source = self.source or await self.resolve()
        mapping = validate_protected_price_mapping(
            getattr(source, "protected_price_mapping_json", {}) or {}
        )
        raw, _, _ = await self._request("detail", {"product_id": product_id})
        _, response_mappings = validate_source_mapping(source.parameter_mapping_json, source.response_mapping_json)
        entries = _walk_path(raw, response_mappings["detail"]["items_path"])
        entry = entries[0] if isinstance(entries, list) and entries else entries if isinstance(entries, dict) else None
        if not isinstance(entry, dict):
            raise ProductSourceError("source_schema_invalid")
        def walk(value: Any, path: str) -> Any:
            node = value
            for part in [piece for piece in path.split(".") if piece]:
                if not isinstance(node, dict):
                    return None
                node = node.get(part)
            return node
        cost = walk(entry, mapping["cost_price"])
        freshness = walk(entry, response_mappings["detail"]["fields"].get("updated_at", ""))
        from common.agent.pricing import parse_fen
        return {"cost_price_fen": parse_fen(cost), "freshness_at": freshness}

    async def _products_from(self, capability: str, raw: Any, limit: int) -> list[InternalProductFacts]:
        source = self.source or await self.resolve()
        _, mappings = validate_source_mapping(source.parameter_mapping_json, source.response_mapping_json)
        entries = _walk_path(raw, mappings[capability]["items_path"])
        if capability == "detail" and isinstance(entries, dict):
            entries = [entries]
        if not isinstance(entries, list):
            raise ProductSourceError("source_schema_invalid")
        fields = mappings[capability]["fields"]
        result: list[InternalProductFacts] = []
        for entry in entries[:limit]:
            if not isinstance(entry, dict):
                continue
            data = {target: _walk_path(entry, path) for target, path in fields.items()}
            data["image_available"] = bool(data.get("image_available"))
            data["availability_state"] = "recorded" if data.get("availability_state") else "unknown"
            try:
                result.append(InternalProductFacts.model_validate(data))
            except Exception:
                raise ProductSourceError("source_schema_invalid")
        return result

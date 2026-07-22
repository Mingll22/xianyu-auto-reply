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
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlencode, urljoin, urlsplit

import aiohttp
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import AgentDebugFixture, AgentProductSource, AgentUserSettings
from common.schemas.product_intelligence import (
    AdminSafeProduct,
    AdminSafeProductPage,
    CategoryOut,
    InternalProductFacts,
    ProductSearchInput,
    derive_category_semantics,
)
from common.services.product_intelligence_service import ProductIntelligenceError


SAFE_PRODUCT_FIELDS = frozenset({
    "product_id", "title", "display_name", "brand", "model", "sku", "model_or_sku", "category_id",
    "category_name", "category_path", "primary_category", "secondary_category", "specification", "description", "image_available",
    "availability_state", "updated_at", "stock_quantity", "unit",
    "wholesale_price_yuan",
})
SAFE_CATEGORY_FIELDS = frozenset({
    "category_id", "name", "path", "parent_id", "level",
    "direct_product_count", "subtree_product_count",
})
AGENT_SAFE_OPENAPI_OUTPUT_FIELDS = frozenset({
    "product_id", "title", "display_name", "brand", "model", "sku", "model_or_sku",
    "category_id", "category_name", "category_path", "primary_category", "secondary_category",
    "specification", "description", "availability_state", "image_available", "updated_at",
    "name", "path", "parent_id", "level", "child_count", "next_cursor", "total_relation",
    "truncated", "total", "limit", "offset", "has_more",
})
PROTECTED_PRICE_FIELDS = frozenset({"recprice", "costprice", "dprecprice", "preprice"})
LEGACY_PROTECTED_PRICE_FIELDS = frozenset({"cost_price"})
FORBIDDEN_FIELD_MARKERS = (
    "authorization", "cookie", "apikey", "accesstoken", "refreshtoken",
    "secret", "rawjson",
)
INPUT_KEYS = frozenset({
    "query", "category_re", "brand", "usercode", "fullname", "category_id",
    "include_children", "only_in_stock", "only_updated", "updated_after", "sort",
    "limit", "offset", "product_id",
})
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


def _contains_protected_output_marker(value: object) -> bool:
    leaf = _canonical(str(value).rsplit(".", 1)[-1])
    return any(marker in leaf for marker in (
        "price", "cost", "profit", "margin", "qty", "quantity", "stock", "inventory",
        "unit", "url", "uri", "authorization", "cookie", "apikey", "token", "secret", "rawjson",
    ))


def product_source_output_mapping_allowed(target: object, source_path: object) -> bool:
    """Keep protected upstream leaves on their one approved server-only meaning.

    Without this check an operator could rename ``costprice`` to ``title`` and
    cross the ProductToolRegistry boundary even though the target name itself
    is allowlisted.
    """
    target_name = str(target or "").strip()
    leaf = _canonical(str(source_path or "").rsplit(".", 1)[-1])
    if not _contains_protected_output_marker(source_path):
        return True
    return (target_name, leaf) in {
        ("stock_quantity", "qty"),
        ("availability_state", "qty"),
        ("unit", "ptypeunit"),
        ("wholesale_price_yuan", "preprice"),
        ("image_available", "picurl"),
    }


def agent_openapi_output_mapping_allowed(source_path: object, internal_name: object) -> bool:
    """Allow dynamic OpenAPI tools to emit only model-safe DTO fields.

    Dynamic tools do not have a capability-specific adapter, so both the raw
    source leaf and the renamed field must pass this check.
    """
    name = str(internal_name or "").strip()
    return name in AGENT_SAFE_OPENAPI_OUTPUT_FIELDS and not _contains_protected_output_marker(source_path)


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
            if (
                target not in permitted
                or _contains_forbidden(target)
                or not isinstance(source_path, str)
                or not source_path.strip()
                or _contains_forbidden(source_path)
                or not product_source_output_mapping_allowed(target, source_path)
            ):
                raise ProductSourceError("source_mapping_invalid")
            safe_fields[target] = source_path.strip()
        required = {"category_id", "name"} if capability == "categories" else ({"product_id", "title"})
        if not required.issubset(safe_fields):
            raise ProductSourceError("source_mapping_invalid")
        items_path = raw_response.get("items_path", "items")
        if not isinstance(items_path, str) or _contains_forbidden(items_path):
            raise ProductSourceError("source_mapping_invalid")
        paging: dict[str, str] = {}
        for key in ("total_path", "limit_path", "offset_path", "has_more_path"):
            path = raw_response.get(key)
            if path is not None:
                if not isinstance(path, str) or not path.strip() or _contains_forbidden(path):
                    raise ProductSourceError("source_mapping_invalid")
                paging[key] = path.strip()
        children_path = raw_response.get("children_path", "children")
        if capability == "categories" and (not isinstance(children_path, str) or not children_path.strip() or _contains_forbidden(children_path)):
            raise ProductSourceError("source_mapping_invalid")
        normalized_responses[capability] = {
            "items_path": items_path,
            "fields": safe_fields,
            **paging,
            **({"children_path": children_path} if capability == "categories" else {}),
        }
    return normalized_parameters, normalized_responses


def validate_protected_price_mapping(value: object) -> dict[str, str]:
    mapping = value if isinstance(value, dict) else {}
    if not mapping:
        return {}
    keys = set(mapping)
    is_legacy = keys == LEGACY_PROTECTED_PRICE_FIELDS
    unknown = keys - PROTECTED_PRICE_FIELDS
    if not is_legacy and (unknown or not keys):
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
                        if response.status == 404:
                            raise ProductSourceError("product_not_found")
                        if response.status >= 400:
                            raise ProductSourceError("source_unavailable")
                        chunks: list[bytes] = []
                        body_size = 0
                        async for chunk in response.content.iter_chunked(64 * 1024):
                            body_size += len(chunk)
                            if body_size > self.MAX_BODY_BYTES:
                                raise ProductSourceError("source_response_too_large")
                            chunks.append(chunk)
                        body = b"".join(chunks)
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


_PUBLIC_TITLE_SENSITIVE = re.compile(
    r"(?:\u00a5|\uffe5|(?:\u539f|\u552e|\u53c2\u8003|\u6279\u53d1|\u6210\u672c|\u6700\u4f4e)?\u4ef7(?:\u683c)?|\u6279\u53d1|\u6210\u672c|\u6bdb\u5229|\u5229\u6da6(?:\u7387)?|"
    r"recprice|preprice|costprice|wholesale|minimum[ _-]?price|reference[ _-]?price|profit|margin)",
    re.IGNORECASE,
)
_PUBLIC_TITLE_SUFFIX = re.compile(r"\s*[-—_](?:\d{3,6}|推荐.*|严禁.*)\s*$", re.IGNORECASE)


def _safe_text(value: Any, *, limit: int) -> str | None:
    if isinstance(value, list):
        value = " / ".join(str(part).strip() for part in value if str(part).strip())
    if value is None:
        return None
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()
    marker = _PUBLIC_TITLE_SENSITIVE.search(text)
    if marker:
        text = text[:marker.start()].rstrip(" \t-\u2014_:：,，;；")
    text = _PUBLIC_TITLE_SUFFIX.sub("", text).rstrip(" \t-\u2014_:：,，;；")
    return text[:limit] or None


def _availability(value: Any) -> str:
    if isinstance(value, bool):
        return "in_stock" if value else "out_of_stock"
    if isinstance(value, (int, float)):
        return "in_stock" if value > 0 else "out_of_stock"
    return "unknown"


def _admin_money(value: Any) -> str | None:
    """Format one explicitly approved owner-admin price without leaking raw data."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount <= 0 or amount > Decimal("9999999999.99"):
        return None
    return f"{amount.quantize(Decimal('0.01')):.2f}"


class ProductSourceRouter:
    def __init__(self, session: AsyncSession, platform_user_id: int):
        self.session = session
        self.platform_user_id = platform_user_id
        self.source: AgentProductSource | None = None

    @staticmethod
    def _scoped_id(source_id: int, value: str) -> str:
        return f"src:{source_id}:{value}"

    @staticmethod
    def _parse_scoped_id(value: str) -> tuple[int | None, str]:
        match = re.match(r"^src:(\d+):(.*)$", value)
        return (int(match.group(1)), match.group(2)) if match else (None, value)

    def _child(self, source: AgentProductSource) -> "ProductSourceRouter":
        child = ProductSourceRouter(self.session, self.platform_user_id)
        child.source = source
        return child

    def _validate_resolved_source(self, source: AgentProductSource) -> AgentProductSource:
        if source.platform_user_id != self.platform_user_id:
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
        return source

    async def field_contract(self, stable_tool_name: str):
        """Return the exact input/output contract honored by every routed source."""
        from common.agent.product_tools import ProductToolFieldContract, product_tool_field_contract

        sources = [self.source] if self.source is not None else await self.resolve_all()
        contracts = []
        capability = {
            "product.list_categories": "categories",
            "product.search_products": "search",
            "product.get_product_detail": "detail",
        }.get(stable_tool_name)
        if capability is None:
            return ProductToolFieldContract(frozenset(), frozenset())
        for source in sources:
            parameters, responses = validate_source_mapping(
                source.parameter_mapping_json,
                source.response_mapping_json,
            )
            contracts.append(
                product_tool_field_contract(
                    stable_tool_name,
                    adapter_input_fields=parameters[capability],
                    adapter_output_fields=responses[capability]["fields"],
                )
            )
        if not contracts:
            return ProductToolFieldContract(frozenset(), frozenset())
        return ProductToolFieldContract(
            input_fields=frozenset.intersection(*(contract.input_fields for contract in contracts)),
            output_fields=frozenset.intersection(*(contract.output_fields for contract in contracts)),
        )

    async def resolve_all(self) -> list[AgentProductSource]:
        setting = (await self.session.execute(select(AgentUserSettings).where(
            AgentUserSettings.platform_user_id == self.platform_user_id,
        ))).scalar_one_or_none()
        active_id = getattr(setting, "active_product_source_id", None) if setting else None
        rows = list((await self.session.execute(select(AgentProductSource).where(
            AgentProductSource.platform_user_id == self.platform_user_id,
            AgentProductSource.enabled.is_(True),
        ).order_by(AgentProductSource.id.asc()))).scalars())
        rows.sort(key=lambda row: (row.id != active_id, row.id))
        valid: list[AgentProductSource] = []
        for row in rows:
            try:
                valid.append(self._validate_resolved_source(row))
            except ProductSourceError:
                continue
        if not valid:
            raise ProductSourceError("source_not_configured")
        return valid

    async def resolve(self) -> AgentProductSource:
        if self.source is not None:
            return self._validate_resolved_source(self.source)
        self.source = (await self.resolve_all())[0]
        return self.source

    async def snapshot(self) -> ProductSourceSnapshot | None:
        try:
            sources = await self.resolve_all() if self.source is None else [await self.resolve()]
        except ProductSourceError:
            return None
        if len(sources) == 1:
            source = sources[0]
            return ProductSourceSnapshot(source.id, source.version, source_config_hash(source), source.name)
        digest = hashlib.sha256("|".join(source_config_hash(row) for row in sources).encode()).hexdigest()
        return ProductSourceSnapshot(0, max(row.version for row in sources), digest, f"{len(sources)} 个商品数据源")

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
        if self.source is None:
            sources = await self.resolve_all()
            combined: list[CategoryOut] = []
            for source in sources:
                for row in await self._child(source).category_tree():
                    def scope_category(item: CategoryOut) -> CategoryOut:
                        return item.model_copy(update={
                            "id": self._scoped_id(source.id, item.id),
                            "type_id": self._scoped_id(source.id, item.type_id or item.id),
                            "parent_id": self._scoped_id(source.id, item.parent_id) if item.parent_id else None,
                            "children": [scope_category(child) for child in item.children],
                        })
                    combined.append(scope_category(row))
            return combined
        raw, _, _ = await self._request("categories", {})
        _, mappings = validate_source_mapping((self.source or await self.resolve()).parameter_mapping_json, (self.source or await self.resolve()).response_mapping_json)
        entries = _walk_path(raw, mappings["categories"]["items_path"])
        if not isinstance(entries, list):
            raise ProductSourceError("source_schema_invalid")
        fields = mappings["categories"]["fields"]
        children_path = mappings["categories"].get("children_path", "children")
        seen = 0

        def convert(entry: Any, depth: int) -> CategoryOut | None:
            nonlocal seen
            if not isinstance(entry, dict) or seen >= 2000:
                return None
            seen += 1
            data = {target: _walk_path(entry, path) for target, path in fields.items()}
            direct_count = data.get("direct_product_count")
            subtree_count = data.get("subtree_product_count")
            category_id = _safe_text(data.get("category_id"), limit=64)
            name = _safe_text(data.get("name"), limit=200)
            if not category_id or not name:
                raise ProductSourceError("source_schema_invalid")
            children = [child for raw_child in (_walk_path(entry, children_path) or []) if (child := convert(raw_child, depth + 1)) is not None]
            try:
                return CategoryOut(
                    id=category_id,
                    type_id=category_id,
                    name=name,
                    path=_safe_text(data.get("path"), limit=500),
                    parent_id=_safe_text(data.get("parent_id"), limit=64),
                    level=int(data["level"]) if data.get("level") is not None else depth,
                    direct_product_count=int(direct_count) if direct_count is not None else None,
                    subtree_product_count=int(subtree_count) if subtree_count is not None else None,
                    children=children,
                )
            except (TypeError, ValueError):
                raise ProductSourceError("source_schema_invalid")

        return [row for entry in entries if (row := convert(entry, 1)) is not None]

    async def search_page(self, payload: ProductSearchInput) -> tuple[list[InternalProductFacts], str]:
        if self.source is None:
            sources = await self.resolve_all()
            scoped_source_id, raw_category_id = self._parse_scoped_id(payload.category_id or "")
            if scoped_source_id is not None:
                sources = [source for source in sources if source.id == scoped_source_id]
                if not sources:
                    raise ProductSourceError("source_not_configured")
            combined: list[InternalProductFacts] = []
            exact = True
            per_source = min(100, max(payload.limit + payload.offset, payload.limit))
            for source in sources:
                child_payload = payload.model_copy(update={
                    "category_id": raw_category_id or None,
                    "offset": 0,
                    "limit": per_source,
                })
                rows, total_mode = await self._child(source).search_page(child_payload)
                exact = exact and total_mode == "exact"
                combined.extend(row.model_copy(update={
                    "product_id": self._scoped_id(source.id, row.product_id),
                    "category_id": self._scoped_id(source.id, row.category_id) if row.category_id else None,
                }) for row in rows)
            return combined[payload.offset:payload.offset + payload.limit], "exact" if exact else "unknown"
        raw, _, _ = await self._request("search", payload.model_dump())
        rows = await self._products_from("search", raw, payload.limit)
        _, mappings = validate_source_mapping((self.source or await self.resolve()).parameter_mapping_json, (self.source or await self.resolve()).response_mapping_json)
        total = _walk_path(raw, mappings["search"].get("total_path", "total"))
        return rows, "exact" if isinstance(total, int) else "unknown"

    async def catalog_page(self, payload: ProductSearchInput) -> AdminSafeProductPage:
        if self.source is None:
            sources = await self.resolve_all()
            scoped_source_id, raw_category_id = self._parse_scoped_id(payload.category_id or "")
            if scoped_source_id is not None:
                sources = [source for source in sources if source.id == scoped_source_id]
                if not sources:
                    raise ProductSourceError("source_not_configured")
            collected: list[AdminSafeProduct] = []
            total = 0
            fetch_limit = min(100, max(payload.limit + payload.offset, payload.limit))
            for source in sources:
                page = await self._child(source).catalog_page(payload.model_copy(update={
                    "category_id": raw_category_id or None,
                    "offset": 0,
                    "limit": fetch_limit,
                }))
                total += page.total
                collected.extend(item.model_copy(update={
                    "product_id": self._scoped_id(source.id, item.product_id),
                    "category_id": self._scoped_id(source.id, item.category_id) if item.category_id else None,
                }) for item in page.items)
            items = collected[payload.offset:payload.offset + payload.limit]
            return AdminSafeProductPage(items=items, total=total, limit=payload.limit, offset=payload.offset, has_more=payload.offset + len(items) < total)
        raw, _, _ = await self._request("search", payload.model_dump())
        rows = await self._products_from("search", raw, payload.limit)
        # The live inventory API exposes a ``brand`` filter, but legacy rows
        # often leave ``brandname`` empty while retaining the brand in
        # ``fullname``.  Preserve the declared filter first, then use the
        # service's verified full-text ``q`` semantics as a bounded fallback.
        if payload.brand and not rows:
            fallback_query = " ".join(part for part in (payload.brand, payload.query) if part)
            fallback = payload.model_copy(update={"query": fallback_query, "brand": None})
            raw, _, _ = await self._request("search", fallback.model_dump())
            rows = await self._products_from("search", raw, payload.limit)
        _, mappings = validate_source_mapping((self.source or await self.resolve()).parameter_mapping_json, (self.source or await self.resolve()).response_mapping_json)
        mapping = mappings["search"]
        source = self.source or await self.resolve()
        protected_mapping = validate_protected_price_mapping(
            getattr(source, "protected_price_mapping_json", {}) or {}
        )
        raw_entries = _walk_path(raw, mapping["items_path"])
        admin_meta: dict[str, dict[str, Any]] = {}
        if isinstance(raw_entries, list):
            fields = mapping["fields"]
            product_id_path = fields.get("product_id", "")
            quantity_path = fields.get("stock_quantity") or fields.get("availability_state", "")
            unit_path = fields.get("unit", "")
            wholesale_path = protected_mapping.get("preprice", "")
            for entry in raw_entries:
                if not isinstance(entry, dict):
                    continue
                product_id = _safe_text(_walk_path(entry, product_id_path), limit=64)
                raw_quantity = _walk_path(entry, quantity_path) if quantity_path else None
                stock_quantity = None
                if isinstance(raw_quantity, (int, float)) and not isinstance(raw_quantity, bool) and raw_quantity >= 0:
                    stock_quantity = float(raw_quantity)
                if product_id:
                    admin_meta[product_id] = {
                        "stock_quantity": stock_quantity,
                        "unit": _safe_text(_walk_path(entry, unit_path), limit=40) if unit_path else None,
                        # This value is scoped to the owner-admin catalog response only.
                        "wholesale_price_yuan": _admin_money(_walk_path(entry, wholesale_path)) if wholesale_path else None,
                    }
        total = _walk_path(raw, mapping.get("total_path", "total"))
        returned_limit = _walk_path(raw, mapping.get("limit_path", "limit"))
        returned_offset = _walk_path(raw, mapping.get("offset_path", "offset"))
        has_more = _walk_path(raw, mapping.get("has_more_path", "has_next"))
        safe_items = [
            {
                "product_id": row.product_id,
                "title": row.title,
                "brand": row.brand,
                "model": row.model,
                "sku": row.sku,
                "model_or_sku": row.model_or_sku,
                "category_id": row.category_id,
                "category_name": row.category_name,
                "category_path": row.category_path,
                "availability_state": row.availability_state,
                "image_available": row.image_available,
                "updated_at": row.updated_at,
                "specification": row.specification,
                "description": row.description,
                "stock_quantity": admin_meta.get(row.product_id, {}).get("stock_quantity"),
                "unit": admin_meta.get(row.product_id, {}).get("unit"),
                "wholesale_price_yuan": admin_meta.get(row.product_id, {}).get("wholesale_price_yuan"),
            }
            for row in rows
        ]
        safe_total = int(total) if isinstance(total, (int, float)) and total >= 0 else payload.offset + len(rows)
        safe_limit = int(returned_limit) if isinstance(returned_limit, (int, float)) else payload.limit
        safe_offset = int(returned_offset) if isinstance(returned_offset, (int, float)) else payload.offset
        return AdminSafeProductPage(
            items=safe_items,
            total=safe_total,
            limit=min(max(safe_limit, 1), 100),
            offset=max(safe_offset, 0),
            has_more=bool(has_more) if isinstance(has_more, bool) else safe_offset + len(rows) < safe_total,
        )

    async def product(self, product_id: str) -> InternalProductFacts:
        if self.source is None:
            sources = await self.resolve_all()
            scoped_source_id, raw_product_id = self._parse_scoped_id(product_id)
            if scoped_source_id is not None:
                sources = [source for source in sources if source.id == scoped_source_id]
                if not sources:
                    raise ProductSourceError("source_not_configured")
            for source in sources:
                try:
                    row = await self._child(source).product(raw_product_id)
                    return row.model_copy(update={
                        "product_id": self._scoped_id(source.id, row.product_id),
                        "category_id": self._scoped_id(source.id, row.category_id) if row.category_id else None,
                    })
                except ProductSourceError as exc:
                    if exc.code not in {"product_not_found", "source_schema_invalid"}:
                        raise
            raise ProductSourceError("product_not_found")
        raw, _, _ = await self._request("detail", {"product_id": product_id})
        rows = await self._products_from("detail", raw, 1)
        if not rows:
            raise ProductSourceError("source_schema_invalid")
        return rows[0]

    async def catalog_product(self, product_id: str) -> AdminSafeProduct:
        """Owner-admin detail projection with stock and mapped wholesale price."""
        if self.source is None:
            sources = await self.resolve_all()
            scoped_source_id, raw_product_id = self._parse_scoped_id(product_id)
            if scoped_source_id is not None:
                sources = [source for source in sources if source.id == scoped_source_id]
                if not sources:
                    raise ProductSourceError("source_not_configured")
            for source in sources:
                try:
                    row = await self._child(source).catalog_product(raw_product_id)
                    return row.model_copy(update={
                        "product_id": self._scoped_id(source.id, row.product_id),
                        "category_id": self._scoped_id(source.id, row.category_id) if row.category_id else None,
                    })
                except ProductSourceError as exc:
                    if exc.code not in {"product_not_found", "source_schema_invalid"}:
                        raise
            raise ProductSourceError("product_not_found")
        raw, _, _ = await self._request("detail", {"product_id": product_id})
        rows = await self._products_from("detail", raw, 1)
        if not rows:
            raise ProductSourceError("source_schema_invalid")
        source = self.source or await self.resolve()
        _, response_mappings = validate_source_mapping(
            source.parameter_mapping_json,
            source.response_mapping_json,
        )
        entries = _walk_path(raw, response_mappings["detail"]["items_path"])
        entry = entries[0] if isinstance(entries, list) and entries else entries if isinstance(entries, dict) else None
        if not isinstance(entry, dict):
            raise ProductSourceError("source_schema_invalid")
        protected = validate_protected_price_mapping(
            getattr(source, "protected_price_mapping_json", {}) or {}
        )
        wholesale_path = protected.get("preprice", "")
        wholesale = _admin_money(_walk_path(entry, wholesale_path)) if wholesale_path else None
        return AdminSafeProduct.model_validate({
            **rows[0].model_dump(),
            "wholesale_price_yuan": wholesale,
        })

    async def protected_price(self, product_id: str) -> dict[str, Any]:
        """Resolve only the server-side cost mapping; never return raw response."""
        if self.source is None:
            sources = await self.resolve_all()
            scoped_source_id, raw_product_id = self._parse_scoped_id(product_id)
            if scoped_source_id is not None:
                sources = [source for source in sources if source.id == scoped_source_id]
                if not sources:
                    raise ProductSourceError("source_not_configured")
            for source in sources:
                try:
                    return await self._child(source).protected_price(raw_product_id)
                except ProductSourceError as exc:
                    if exc.code not in {"product_not_found", "source_schema_invalid"}:
                        raise
            raise ProductSourceError("product_not_found")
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
        from common.models.pricing import PricingPolicySettings
        policy = (await self.session.execute(select(PricingPolicySettings).where(
            PricingPolicySettings.platform_user_id == self.platform_user_id
        ))).scalar_one_or_none()
        if policy is None or str(getattr(policy, "pricing_basis_mode", "")) != "cost_markup_v1":
            raise ProductSourceError("pricing_not_configured")
        selected_fields = tuple(getattr(policy, "selected_cost_fields_json", None) or ())
        protected_mapping = mapping
        if set(protected_mapping) == LEGACY_PROTECTED_PRICE_FIELDS:
            # Legacy rows remain readable but cannot activate cost_markup_v1.
            raise ProductSourceError("pricing_policy_invalid")
        # Upstream JSON prices are expressed in yuan and commonly arrive as
        # numbers (for example ``850.0``). Convert them to canonical decimal
        # text at the adapter boundary so the pricing engine never performs
        # binary-float arithmetic or mistakes an integer yuan value for fen.
        raw_values = {
            field: _admin_money(walk(entry, protected_mapping.get(field, field)))
            for field in selected_fields
        }
        # Quote freshness measures when the protected price was retrieved from
        # the live owner-scoped source. The upstream product modification time
        # describes catalog edits and can legitimately be months old even
        # though this request just confirmed the current wholesale value.
        freshness = datetime.now(timezone.utc)
        from common.agent.pricing import aggregate_cost_basis_fen
        return {"cost_basis_fen": aggregate_cost_basis_fen(raw_values, selected_fields), "freshness_at": freshness}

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
            data["title"] = _safe_text(data.get("title"), limit=500)
            semantics = derive_category_semantics(
                display_name=data["title"] or "",
                matched_category_path_compact=data.get("category_path"),
            )
            data["display_name"] = semantics.display_name
            for key, size in (("brand", 200), ("model", 200), ("sku", 200), ("model_or_sku", 200), ("category_id", 64), ("category_name", 200), ("category_path", 500), ("specification", 500), ("description", 1000), ("unit", 40), ("updated_at", 100)):
                data[key] = _safe_text(data.get(key), limit=size)
            sku = data.get("sku") or data.get("model_or_sku")
            data["sku"] = sku
            data["model_or_sku"] = data.get("model_or_sku") or sku
            if not data.get("category_name") and data.get("category_path"):
                data["category_name"] = str(data["category_path"]).split(" / ")[-1]
            if semantics.category_path:
                data["category_path"] = semantics.category_path
                data["category_name"] = semantics.secondary_category or semantics.primary_category
            data["primary_category"] = semantics.primary_category
            data["secondary_category"] = semantics.secondary_category
            data["image_available"] = bool(data.get("image_available"))
            raw_quantity = data.get("stock_quantity")
            data["stock_quantity"] = (
                float(raw_quantity)
                if isinstance(raw_quantity, (int, float))
                and not isinstance(raw_quantity, bool)
                and raw_quantity >= 0
                else None
            )
            data["availability_state"] = _availability(
                data.get("availability_state")
                if data.get("availability_state") is not None
                else data.get("stock_quantity")
            )
            try:
                result.append(InternalProductFacts.model_validate({
                    key: value for key, value in data.items()
                    if key in InternalProductFacts.model_fields
                }))
            except Exception:
                raise ProductSourceError("source_schema_invalid")
        return result

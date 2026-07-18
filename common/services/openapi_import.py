"""Controlled OpenAPI import for owner-scoped, read-only product tools.

This module deliberately accepts only GET operations and stores schemas, not
the original document or security credentials.  It is metadata, never code.
"""
from __future__ import annotations

import re
from copy import deepcopy
from typing import Any
from urllib.parse import urlsplit

from common.services.product_source_router import ProductSourceError

_NAME = re.compile(r"[^A-Za-z0-9_.-]+")
_PATH_PARAMETER = re.compile(r"\{([A-Za-z][A-Za-z0-9_-]{0,63})\}")
_SECRET_FIELD_MARKERS = (
    "authorization",
    "cookie",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "secret",
    "raw_json",
)


def _resolve(doc: dict[str, Any], value: Any) -> Any:
    if not isinstance(value, dict) or "$ref" not in value:
        return value
    ref = value.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#/"):
        raise ProductSourceError("openapi_ref_not_supported")
    node: Any = doc
    for part in ref[2:].split("/"):
        if not isinstance(node, dict) or part not in node:
            raise ProductSourceError("openapi_ref_not_found")
        node = node[part]
    return _resolve(doc, node)


def _safe_name(value: str) -> str:
    compact = _NAME.sub("_", value).strip("._-").lower()[:48]
    return compact or "operation"


def _safe_path(value: str) -> str:
    parsed = urlsplit(value)
    if not value.startswith("/") or parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ProductSourceError("openapi_path_invalid")
    without_parameters = _PATH_PARAMETER.sub("parameter", value)
    if "{" in without_parameters or "}" in without_parameters:
        raise ProductSourceError("openapi_path_invalid")
    if any(segment in {".", ".."} or "%2e" in segment.casefold() for segment in value.split("/") if segment):
        raise ProductSourceError("openapi_path_invalid")
    return value


def _schema(doc: dict[str, Any], raw: Any, *, depth: int = 0) -> dict[str, Any]:
    if depth > 6:
        return {"type": "object", "description": "嵌套层级已限制"}
    node = _resolve(doc, raw)
    if not isinstance(node, dict):
        return {"type": "object"}
    result: dict[str, Any] = {}
    for key in (
        "type", "format", "title", "description", "default", "enum",
        "minimum", "maximum", "minLength", "maxLength", "pattern",
        "example", "examples", "deprecated", "readOnly",
    ):
        if key in node:
            result[key] = node[key]
    for union_key in ("anyOf", "oneOf"):
        variants = node.get(union_key)
        if isinstance(variants, list):
            result[union_key] = [_schema(doc, variant, depth=depth + 1) for variant in variants[:8]]
    if isinstance(node.get("properties"), dict):
        result["type"] = "object"
        result["properties"] = {
            str(name): _schema(doc, child, depth=depth + 1)
            for name, child in node["properties"].items()
        }
        required = [str(name) for name in node.get("required", []) if str(name) in result["properties"]]
        if required:
            result["required"] = required
    if "items" in node:
        result["type"] = "array"
        result["items"] = _schema(doc, node["items"], depth=depth + 1)
    return result or {"type": "object"}


def _contains_secret_marker(name: str) -> bool:
    lowered = re.sub(r"[^a-z0-9]+", "_", name.casefold())
    return any(marker in lowered for marker in _SECRET_FIELD_MARKERS)


def schema_leaf_paths(schema: dict[str, Any], prefix: str = "") -> list[tuple[str, dict[str, Any]]]:
    """Return every addressable JSON leaf from a resolved schema.

    Arrays of objects keep the array property in the path (``items.id``), while
    arrays of scalar values are one leaf (``tags``). Structural objects are
    represented by the UI tree and never become independently mappable rows.
    """
    rows: list[tuple[str, dict[str, Any]]] = []
    if not isinstance(schema, dict):
        return rows
    if isinstance(schema.get("properties"), dict):
        for name, child in schema["properties"].items():
            rows.extend(schema_leaf_paths(child, f"{prefix}.{name}" if prefix else str(name)))
        return rows
    if schema.get("type") == "array" and isinstance(schema.get("items"), dict):
        item_schema = schema["items"]
        if isinstance(item_schema.get("properties"), dict):
            rows.extend(schema_leaf_paths(item_schema, prefix))
            return rows
    if prefix:
        rows.append((prefix, schema))
    return rows


def capability_field_mapping(
    operation: dict[str, Any],
    *,
    capability: str,
    parameter_mapping: dict[str, Any],
    response_mapping: dict[str, Any],
    protected_price_mapping: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project an existing product capability mapping onto raw OpenAPI leaves.

    The raw schema path remains the tree identity. ``internal_name`` is the
    application-side contract selected by the operator. This keeps the tree,
    the persisted technical mapping and the runtime adapter on one source of
    truth instead of maintaining a parallel mapping tab.
    """
    mappings = deepcopy(operation.get("field_mapping_json") or {"input": {}, "output": {}})
    input_rows = mappings.get("input", {}) if isinstance(mappings.get("input"), dict) else {}
    output_rows = mappings.get("output", {}) if isinstance(mappings.get("output"), dict) else {}
    for row in (*input_rows.values(), *output_rows.values()):
        if isinstance(row, dict):
            row["mapped"] = False

    capability_parameters = parameter_mapping.get(capability, {}) if isinstance(parameter_mapping, dict) else {}
    if isinstance(capability_parameters, dict):
        for internal_name, source_path in capability_parameters.items():
            row = input_rows.get(str(source_path))
            if isinstance(row, dict) and row.get("mappable", True):
                row["internal_name"] = str(internal_name)
                row["mapped"] = True

    capability_response = response_mapping.get(capability, {}) if isinstance(response_mapping, dict) else {}
    if not isinstance(capability_response, dict):
        capability_response = {}
    items_path = str(capability_response.get("items_path") or "").strip(".")
    response_fields = capability_response.get("fields", capability_response)
    if isinstance(response_fields, dict):
        for internal_name, source_path in response_fields.items():
            full_path = ".".join(part for part in (items_path, str(source_path).strip(".")) if part)
            row = output_rows.get(full_path)
            if isinstance(row, dict) and row.get("mappable", True):
                row["internal_name"] = str(internal_name)
                row["mapped"] = True

    # Promote common inventory leaves to their explicit business semantics.
    # Legacy source rows often used ``qty`` only as a boolean availability
    # hint, which discarded the count the operator needs for customer service.
    # A mapped quantity is enough to derive availability and preserves the
    # actual stock number; the unit is independently operator-controllable.
    conventional_inventory_fields = {
        "qty": "stock_quantity",
        "ptypeunit": "unit",
    }
    for source_path, row in output_rows.items():
        if not isinstance(row, dict) or not row.get("mappable", True):
            continue
        internal_name = conventional_inventory_fields.get(str(source_path).rsplit(".", 1)[-1].casefold())
        if internal_name:
            row["internal_name"] = internal_name
            row["mapped"] = True

    meta_names = {
        "total_path": "total",
        "limit_path": "limit",
        "offset_path": "offset",
        "has_more_path": "has_more",
    }
    for config_name, internal_name in meta_names.items():
        source_path = capability_response.get(config_name)
        row = output_rows.get(str(source_path)) if source_path else None
        if isinstance(row, dict) and row.get("mappable", True):
            row["internal_name"] = internal_name
            row["mapped"] = True

    # Wholesale is a business mapping, not a hidden parallel source setting.
    # It remains a pricing-engine input; the public quote is still generated by
    # pricing.propose_quote rather than exposing this source amount to buyers.
    protected = protected_price_mapping if isinstance(protected_price_mapping, dict) else {}
    wholesale_path = protected.get("preprice")
    if wholesale_path:
        full_path = ".".join(part for part in (items_path, str(wholesale_path).strip(".")) if part)
        row = output_rows.get(full_path)
        if isinstance(row, dict) and row.get("mappable", True):
            row["internal_name"] = "wholesale_price_yuan"
            row["mapped"] = True
    return {"input": input_rows, "output": output_rows}


def parse_openapi(document: dict[str, Any], *, selected: list[str] | None = None) -> list[dict[str, Any]]:
    if not isinstance(document, dict) or not (document.get("openapi") or document.get("swagger")):
        raise ProductSourceError("openapi_document_invalid")
    selected_set = set(selected or [])
    operations: list[dict[str, Any]] = []
    for path, path_item in (document.get("paths") or {}).items():
        if not isinstance(path, str) or not isinstance(path_item, dict):
            continue
        clean_path = _safe_path(path)
        common_parameters = path_item.get("parameters") if isinstance(path_item.get("parameters"), list) else []
        for method, operation in path_item.items():
            if method.lower() != "get" or not isinstance(operation, dict):
                continue
            operation_id = str(operation.get("operationId") or f"get_{path.strip('/').replace('/', '_')}")
            stable_key = operation_id
            if selected_set and stable_key not in selected_set:
                continue
            parameters: list[dict[str, Any]] = []
            for raw in [*common_parameters, *(operation.get("parameters") or [])]:
                param = _resolve(document, raw)
                if not isinstance(param, dict):
                    continue
                location = str(param.get("in") or "query")
                if location not in {"query", "path"}:
                    continue
                name = str(param.get("name") or "")
                if not name or "{" + name + "}" in clean_path and location == "query":
                    continue
                parameters.append(param)
            props: dict[str, Any] = {}
            required: list[str] = []
            mapping: dict[str, str] = {}
            for param in parameters:
                name = str(param["name"])
                props[name] = _schema(document, param.get("schema") or {"type": "string"})
                if param.get("description") and "description" not in props[name]:
                    props[name]["description"] = str(param["description"])
                if param.get("required"):
                    required.append(name)
                mapping[name] = name
            input_schema: dict[str, Any] = {"type": "object", "properties": props}
            if required:
                input_schema["required"] = required
            responses = operation.get("responses") or {}
            success = responses.get("200") or responses.get("201") or next((v for k, v in responses.items() if str(k).startswith("2")), {})
            content = _resolve(document, success).get("content", {}) if isinstance(_resolve(document, success), dict) else {}
            raw_output = next(iter(content.values())).get("schema", {"type": "object"}) if isinstance(content, dict) and content else {"type": "object"}
            output_schema = _schema(document, raw_output)
            input_fields = {
                name: {
                    "internal_name": name,
                    "mapped": True,
                    "mappable": not _contains_secret_marker(name),
                    "description": field.get("description", "") if isinstance(field, dict) else "",
                    "location": next(
                        (str(param.get("in") or "query") for param in parameters if str(param.get("name")) == name),
                        "query",
                    ),
                }
                for name, field in props.items()
            }
            output_fields = {
                path_name: {
                    "internal_name": path_name.split(".")[-1],
                    "mapped": False,
                    "mappable": not _contains_secret_marker(path_name),
                    "description": field.get("description", "") if isinstance(field, dict) else "",
                }
                for path_name, field in schema_leaf_paths(output_schema)
            }
            operations.append({
                "operation_id": operation_id,
                "stable_tool_name": f"openapi.{_safe_name(operation_id)}",
                "display_name": str(operation.get("summary") or operation_id)[:120],
                "description": str(operation.get("description") or operation.get("summary") or "OpenAPI GET 工具")[:1000],
                "method": "GET", "path_template": clean_path,
                "parameter_mapping_json": mapping, "response_mapping_json": {},
                "input_schema_json": input_schema, "output_schema_json": output_schema,
                "field_mapping_json": {"input": input_fields, "output": output_fields},
            })
    if not operations:
        raise ProductSourceError("openapi_no_get_operations")
    return operations

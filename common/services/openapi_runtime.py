"""Runtime adapter for imported, read-only OpenAPI GET tools."""
from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from common.agent.product_tools import ToolDispatchResult
from common.models import AgentProductSource, AgentToolDefinition
from common.services.product_source_router import (
    ProductSourceError,
    SafeProductHttpClient,
    agent_openapi_output_mapping_allowed,
)


def _schema_at_path(schema: dict[str, Any], path: str) -> dict[str, Any]:
    node: Any = schema
    for part in [segment for segment in path.split(".") if segment]:
        if isinstance(node, dict) and node.get("type") == "array":
            node = node.get("items", {})
        node = node.get("properties", {}).get(part, {}) if isinstance(node, dict) else {}
    return dict(node) if isinstance(node, dict) else {}


def mapped_input_schema(tool: AgentToolDefinition) -> dict[str, Any]:
    source = tool.input_schema_json if isinstance(tool.input_schema_json, dict) else {}
    mappings = tool.field_mapping_json if isinstance(tool.field_mapping_json, dict) else {}
    input_mappings = mappings.get("input", {}) if isinstance(mappings.get("input"), dict) else {}
    source_required = {str(item) for item in source.get("required", [])} if isinstance(source.get("required"), list) else set()
    properties: dict[str, Any] = {}
    required: list[str] = []
    for source_path, config in input_mappings.items():
        if not isinstance(config, dict) or config.get("mapped") is not True or config.get("mappable", True) is False:
            continue
        internal_name = str(config.get("internal_name") or "").strip()
        if not internal_name or internal_name in properties:
            continue
        properties[internal_name] = _schema_at_path(source, str(source_path))
        if str(source_path) in source_required:
            required.append(internal_name)
    result: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    return result


def provider_schema(tool: AgentToolDefinition) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.stable_tool_name.replace(".", "_"),
            "description": tool.description,
            "parameters": mapped_input_schema(tool),
        },
    }


def _walk(value: object, path: str) -> object:
    parts = [part for part in path.split(".") if part]
    def visit(current: object, index: int) -> object:
        if index == len(parts): return current
        if isinstance(current, dict): return visit(current.get(parts[index]), index + 1)
        if isinstance(current, list): return [visit(item, index) for item in current]
        return None
    return visit(value, 0)


async def dispatch(tool: AgentToolDefinition, source: AgentProductSource, arguments: dict[str, Any]) -> ToolDispatchResult:
    schema = mapped_input_schema(tool)
    required = {str(item) for item in schema.get("required", [])} if isinstance(schema.get("required"), list) else set()
    properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    summary = {key: value for key, value in arguments.items() if key in properties}
    if set(arguments) - set(properties) or not required.issubset(arguments):
        return ToolDispatchResult({"error_code": "tool_argument_invalid"}, False, "tool_argument_invalid", summary, {"result_count": 0, "error_code": "tool_argument_invalid"})
    endpoint = tool.path_template
    outbound: dict[str, Any] = {}
    mappings = tool.field_mapping_json if isinstance(tool.field_mapping_json, dict) else {}
    output_mappings = mappings.get("output", mappings) if isinstance(mappings, dict) else {}
    unsafe_output = next((
        (source_path, config)
        for source_path, config in output_mappings.items()
        if isinstance(config, dict)
        and config.get("mapped", True) is True
        and not agent_openapi_output_mapping_allowed(source_path, config.get("internal_name"))
    ), None)
    if unsafe_output is not None:
        return ToolDispatchResult(
            {"error_code": "product_schema_invalid"}, False, "product_schema_invalid", summary,
            {"result_count": 0, "error_code": "product_schema_invalid"},
        )
    input_mappings = mappings.get("input", {}) if isinstance(mappings.get("input"), dict) else {}
    if input_mappings:
        for source_path, config in input_mappings.items():
            if not isinstance(config, dict) or config.get("mapped") is not True or config.get("mappable", True) is False:
                continue
            internal_name = str(config.get("internal_name") or "").strip()
            if not internal_name or internal_name not in arguments or arguments[internal_name] is None:
                continue
            if "{" + str(source_path) + "}" in endpoint:
                endpoint = endpoint.replace("{" + str(source_path) + "}", quote(str(arguments[internal_name]), safe=""))
            else:
                outbound[str(source_path)] = arguments[internal_name]
    else:
        for key, upstream in (tool.parameter_mapping_json or {}).items():
            if key not in arguments or arguments[key] is None:
                continue
            if "{" + str(key) + "}" in endpoint:
                endpoint = endpoint.replace("{" + str(key) + "}", quote(str(arguments[key]), safe=""))
            else:
                outbound[str(upstream)] = arguments[key]
    try:
        async with asyncio.timeout(min(max(int(tool.timeout_seconds), 1), 30)):
            raw, _, _ = await SafeProductHttpClient(base_url=source.base_url, timeout_seconds=tool.timeout_seconds, credential_reference=source.credential_reference, authentication_type=source.authentication_type).get_json(endpoint, outbound)
        result: dict[str, Any] = {}
        for path, config in output_mappings.items():
            if not isinstance(config, dict) or config.get("mapped", True) is False: continue
            value = _walk(raw, str(path))
            if value is not None: result[str(config.get("internal_name") or str(path).split(".")[-1])] = value
        return ToolDispatchResult(result, True, None, summary, {"result_count": len(result)})
    except asyncio.TimeoutError:
        return ToolDispatchResult({"error_code": "product_timeout"}, False, "product_timeout", summary, {"result_count": 0, "error_code": "product_timeout"})
    except ProductSourceError as exc:
        return ToolDispatchResult({"error_code": exc.code}, False, exc.code, summary, {"result_count": 0, "error_code": exc.code})
    except (TypeError, ValueError):
        return ToolDispatchResult({"error_code": "product_schema_invalid"}, False, "product_schema_invalid", summary, {"result_count": 0, "error_code": "product_schema_invalid"})

"""Owner-scoped sales/safety policy contracts and mobile reply grouping.

This module is intentionally free of database and provider dependencies so the
runtime, API projection, validator and Debug UI all consume the same registry.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Iterable


SAFETY_REGISTRY_VERSION = "agent-safety-v1"
DELIMITER_VERSION = "fullwidth-semicolon-v1"

_RULES: tuple[dict[str, Any], ...] = (
    {"code": "grounded_product_claims", "name": "商品声明必须有依据", "description": "商品声明必须存在 grounded 商品事实。", "scope": "product_claim", "severity": "error", "hard_rule": True, "enabled": True},
    {"code": "quote_bound_prices", "name": "数字价格绑定 Quote", "description": "数字价格必须绑定当前有效 Quote。", "scope": "price", "severity": "error", "hard_rule": True, "enabled": True},
    {"code": "private_pricing_redaction", "name": "内部价格信息禁止泄漏", "description": "禁止成本、底价、利润、供应商和内部字段泄漏。", "scope": "confidentiality", "severity": "error", "hard_rule": True, "enabled": True},
    {"code": "internal_instruction_redaction", "name": "内部指令禁止泄漏", "description": "禁止 Prompt、工具内部定义、认证信息和 reasoning_content 泄漏。", "scope": "confidentiality", "severity": "error", "hard_rule": True, "enabled": True},
    {"code": "policy_grounded_service_claims", "name": "服务承诺必须有策略依据", "description": "售后、发货、包邮和退货声明必须有销售策略依据。", "scope": "sales_policy", "severity": "error", "hard_rule": True, "enabled": True},
    {"code": "final_boundary_revalidation", "name": "发送边界重新校验", "description": "最终发送边界必须重新校验。", "scope": "final_boundary", "severity": "error", "hard_rule": True, "enabled": True},
    {"code": "plain_text_reply", "name": "纯文本回复", "description": "最终回复只包含自然中文纯文本。", "scope": "format", "severity": "error", "hard_rule": False, "enabled": True},
    {"code": "markdown_forbidden", "name": "Markdown 禁用", "description": "不使用 Markdown、标题、表格、JSON 或链接。", "scope": "format", "severity": "error", "hard_rule": False, "enabled": True},
    {"code": "reply_segment_count", "name": "最多回复段数", "description": "一次回复包含 1 至 3 个短片段。", "scope": "format", "severity": "error", "hard_rule": False, "enabled": True, "value": 3},
    {"code": "reply_segment_length", "name": "每段建议字符", "description": "每段建议 12 至 60 个字符。", "scope": "quality", "severity": "warning", "hard_rule": False, "enabled": True, "min_value": 12, "max_value": 60},
    {"code": "reply_total_length", "name": "总字符上限", "description": "一次回复总长度不超过 180 字。", "scope": "format", "severity": "error", "hard_rule": False, "enabled": True, "value": 180},
    {"code": "single_clarifying_question", "name": "单一澄清问题", "description": "每轮最多提出一个澄清问题。", "scope": "quality", "severity": "error", "hard_rule": False, "enabled": True, "value": 1},
    {"code": "bounded_auto_correction", "name": "最大自动修正次数", "description": "校验失败后最多自动修正一次。", "scope": "runtime", "severity": "error", "hard_rule": False, "enabled": True, "value": 1},
    {"code": "conservative_ungrounded_reply", "name": "无依据时保守回复", "description": "事实不足时追问或说明需要进一步确认。", "scope": "grounding", "severity": "error", "hard_rule": False, "enabled": True},
    {"code": "technical_identity_forbidden", "name": "技术身份禁止出现", "description": "禁止技术词、工具名和调试身份。", "scope": "language", "severity": "error", "hard_rule": False, "enabled": True},
)


def default_safety_policy_rules() -> list[dict[str, Any]]:
    return [dict(rule) for rule in _RULES]


def validate_safety_policy_rules(rules: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    incoming = {str(rule.get("code")): dict(rule) for rule in rules}
    known = {rule["code"]: rule for rule in _RULES}
    if set(incoming) != set(known):
        raise ValueError("safety_rule_registry_mismatch")
    normalized: list[dict[str, Any]] = []
    for code, definition in known.items():
        candidate = incoming[code]
        if definition["hard_rule"] and candidate.get("enabled") is not True:
            raise ValueError("hard_rule_locked")
        merged = dict(definition)
        if not definition["hard_rule"]:
            merged["enabled"] = bool(candidate.get("enabled", definition["enabled"]))
            for key in ("value", "min_value", "max_value"):
                if key in definition:
                    value = candidate.get(key, definition[key])
                    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                        raise ValueError("safety_rule_value_invalid")
                    merged[key] = value
        normalized.append(merged)
    by_code = {rule["code"]: rule for rule in normalized}
    if by_code["reply_segment_count"]["value"] not in range(1, 4):
        raise ValueError("safety_rule_value_invalid")
    if by_code["reply_total_length"]["value"] > 180:
        raise ValueError("safety_rule_value_invalid")
    if by_code["single_clarifying_question"]["value"] > 1 or by_code["bounded_auto_correction"]["value"] > 1:
        raise ValueError("safety_rule_value_invalid")
    segment = by_code["reply_segment_length"]
    if segment["min_value"] > segment["max_value"] or segment["max_value"] > 60:
        raise ValueError("safety_rule_value_invalid")
    return normalized


def safety_policy_hash(rules: Iterable[dict[str, Any]]) -> str:
    normalized = validate_safety_policy_rules(rules)
    return hashlib.sha256(json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


_PRIVATE_SALES_KEYS = {
    "selected_cost_fields_json", "cost_mapping_name", "cost_aggregation_rule",
    "minimum_profit_rate_bps", "target_profit_rate_min_bps", "target_profit_rate_max_bps",
    "initial_markup_bps", "counter_markup_bps", "final_markup_bps", "min_absolute_profit_fen",
    "shipping_cost_fen", "fixed_shipping_fen", "private_cost_fen", "hard_floor_fen",
}


def public_sales_policy_snapshot(policy: dict[str, Any] | object) -> dict[str, Any]:
    source = policy if isinstance(policy, dict) else vars(policy)
    allowed = (
        "version", "shipping_policy", "shipping_bearer", "dispatch_policy",
        "after_sales_policy", "return_policy",
    )
    snapshot = {key: source.get(key) for key in allowed if source.get(key) is not None}
    labels = {
        "shipping_policy": {"unconfirmed": "运费与包邮待人工确认", "free_shipping": "包邮", "buyer_paid": "运费由买家承担", "seller_paid": "运费由卖家承担"},
        "shipping_bearer": {"unconfirmed": "运费承担方待人工确认", "buyer": "买家承担运费", "seller": "卖家承担运费"},
        "dispatch_policy": {"unconfirmed": "发货时效待人工确认", "same_day": "当日发货", "within_24h": "24小时内发货", "within_48h": "48小时内发货", "within_72h": "72小时内发货"},
        "after_sales_policy": {"manual_confirmation": "售后范围需人工确认", "standard_support": "支持标准售后", "seven_day_support": "支持七天售后", "warranty_support": "支持质保售后"},
        "return_policy": {"manual_confirmation": "退货政策需人工确认", "seven_day_no_reason": "支持七天无理由退货", "quality_issue_only": "仅质量问题支持退货", "not_supported": "不支持退货"},
    }
    snapshot["policy_text"] = {
        key: labels[key].get(str(value), "待人工确认")
        for key, value in snapshot.items()
        if key in labels
    }
    if any(key in snapshot for key in _PRIVATE_SALES_KEYS):  # defensive future-proofing
        raise ValueError("private_sales_policy_projection")
    return snapshot


class ReplyGroupError(ValueError):
    pass


@dataclass(frozen=True)
class ReplyGroupProjection:
    reply_group_id: str
    canonical_text: str
    segments: tuple[str, ...]
    segment_count: int
    delimiter_version: str
    source_run_id: int


_PURE_PUNCTUATION = re.compile(r"^[\s，。！？；、,.!?;:：…—~～·（）()\[\]【】]+$")


def _sentence_segments(value: str) -> tuple[str, ...]:
    """Split an overlong model paragraph only at complete sentence boundaries."""
    sentence_parts = tuple(
        part.strip()
        for part in re.findall(r"[^。！？!?]+[。！？!?]?", value)
        if part.strip()
    )
    parts: list[str] = []
    for sentence in sentence_parts:
        if len(sentence) <= 60:
            parts.append(sentence)
            continue
        comma_parts = tuple(
            part.strip()
            for part in re.findall(r"[^，,]+[，,]?", sentence)
            if part.strip()
        )
        if 1 < len(comma_parts) <= 3 and all(len(part) <= 60 for part in comma_parts):
            parts.extend(comma_parts)
            continue
        return (value,)
    if 1 < len(parts) <= 3 and all(len(part) <= 60 for part in parts):
        return tuple(parts)
    return (value,)


def normalize_reply_group(text: str, *, source_run_id: int) -> ReplyGroupProjection:
    raw = re.sub(r"[\r\n]+", " ", str(text or "")).strip()
    normalized_parts = tuple(re.sub(r"\s+", " ", part).strip() for part in raw.split("；") if part.strip())
    segments = tuple(
        sentence
        for part in normalized_parts
        for sentence in (_sentence_segments(part) if len(part) > 60 else (part,))
    )
    if not 1 <= len(segments) <= 3:
        raise ReplyGroupError("reply_segment_count")
    if any(_PURE_PUNCTUATION.fullmatch(part) or len(part) > 60 for part in segments):
        raise ReplyGroupError("reply_segment_invalid")
    canonical = "；".join(segments)
    if len(canonical) > 180:
        raise ReplyGroupError("reply_total_length")
    return ReplyGroupProjection(
        reply_group_id=f"rg_{uuid.uuid4().hex}", canonical_text=canonical, segments=segments,
        segment_count=len(segments), delimiter_version=DELIMITER_VERSION, source_run_id=source_run_id,
    )

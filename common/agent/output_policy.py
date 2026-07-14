"""Agent 客户可见回复的事实与纯文本契约。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from common.agent.pricing import PricingError, QuoteBoundOutputValidator


MAX_CHAT_REPLY_LENGTH = 500
MAX_DISPLAYED_PRODUCTS = 3


class ChatReplyValidationError(ValueError):
    """无法安全修复的客户可见输出。"""

    def __init__(self, code: str, *, evidence: str | None = None, check_object: str | None = None):
        self.code = code
        self.evidence = evidence
        self.check_object = check_object
        super().__init__(code)


_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,}).*$", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_HEADING_RE = re.compile(r"^(\s{0,3})#{1,6}\s+", re.MULTILINE)
_QUOTE_RE = re.compile(r"^\s*>\s?", re.MULTILINE)
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
_BULLET_RE = re.compile(r"^\s*[-+*]\s+", re.MULTILINE)
_EMPHASIS_RE = re.compile(r"(\*\*|__|~~)(.+?)\1")
_SINGLE_EMPHASIS_RE = re.compile(r"(?<!\w)([*_])([^\n*_]+?)\1(?!\w)")
_TRAILING_SPACE_RE = re.compile(r"[ \t]+$", re.MULTILINE)
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_JSON_RE = re.compile(r"^\s*(?:\{[\s\S]*\}|\[[\s\S]*\])\s*$")
_ASCII_ENTITY_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9-]{2,}(?![A-Za-z0-9])")
_WEAK_ENTITY_RE = re.compile(r"^(?:v\d+|\d+[a-z]{0,3})$", re.IGNORECASE)

# 这些是内部实现或原始工具结构，任何一个进入最终客户回复都不能安全修复。
_FORBIDDEN_MARKERS = (
    "reasoning_content", "raw_json", "tool_calls", "product.search_products", "product.get_product_detail",
    "product.list_categories", "deepseek", "authorization", "device id", "device_id", "api_key",
    "reference_price", "reported_quantity", "preprice", "recprice", "costprice", "grossprofit",
    "host.docker.internal", "/api/products", "成本", "批发价", "硬底价", "毛利", "利润率", "计算公式", "系统 prompt",
)
_UNSAFE_PROMISES = (
    "实时库存", "保证有货", "一定有货", "最低价", "最终成交价", "保证价格", "发货时间",
    "保证发货", "退款结果", "售后结果",
)
_UNSUPPORTED_PRODUCT_CLAIMS = (
    "轻量好上手", "控球更稳", "控球更精准", "追求旋转", "适合打旋转",
    "适合喜欢", "适合追求", "力量感的打法", "就是这三款", "只有这三款",
)


def normalize_chat_plain_text(value: Any, *, max_length: int = MAX_CHAT_REPLY_LENGTH) -> str:
    """把可恢复的 Markdown 展示格式收敛为聊天纯文本，且保持幂等。"""
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _FENCE_RE.sub("", text)
    text = _LINK_RE.sub(lambda match: match.group(1).strip(), text)
    text = _INLINE_CODE_RE.sub(lambda match: match.group(1), text)
    text = _HEADING_RE.sub(r"\1", text)
    text = _QUOTE_RE.sub("", text)

    # 表格在聊天窗口不可读：保留单元格可见文字，而不是保留 Markdown 管道符。
    lines: list[str] = []
    bullet_index = 1
    for line in text.split("\n"):
        if _TABLE_SEPARATOR_RE.match(line):
            continue
        if "|" in line and line.strip().startswith("|"):
            line = "；".join(part.strip() for part in line.strip().strip("|").split("|") if part.strip())
        if _BULLET_RE.match(line):
            line = _BULLET_RE.sub(f"{bullet_index}. ", line, count=1)
            bullet_index += 1
        lines.append(line)
    text = "\n".join(lines)

    # 仅移除成对格式标记，未成对的普通星号、井号与型号字符会保留。
    previous = None
    while previous != text:
        previous = text
        text = _EMPHASIS_RE.sub(r"\2", text)
        text = _SINGLE_EMPHASIS_RE.sub(r"\2", text)
    text = _TRAILING_SPACE_RE.sub("", text)
    text = _BLANK_LINES_RE.sub("\n\n", text).strip()
    if max_length < 1:
        return ""
    # Python 按 Unicode code point 截断；不会切开 UTF-8 字节、价格符号或中文字符。
    return text[:max_length].rstrip()


def _tool_matches(tool_summaries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for summary in tool_summaries:
        rows = summary.get("products") if isinstance(summary, dict) else None
        if isinstance(rows, list):
            matches.extend(row for row in rows if isinstance(row, dict))
    return matches


def _displayed_grounded_product_count(text: str, summaries: Iterable[dict[str, Any]]) -> int:
    """Count only complete, grounded product titles visible to the customer.

    This is deliberately a validation boundary rather than a text rewrite: a
    fourth product must be corrected by the Provider so its surrounding prose
    remains coherent.  We only use persisted safe tool summaries, never model
    guesses or title-derived IDs.
    """
    visible_titles: set[str] = set()
    folded = text.casefold()
    for match in _tool_matches(summaries):
        title = str(match.get("title") or "").strip()
        if title and title.casefold() in folded:
            visible_titles.add(title.casefold())
    return len(visible_titles)


def final_reply_instruction(
    tool_summaries: Iterable[dict[str, Any]],
    *,
    grounded_tool_summaries: Iterable[dict[str, Any]] | None = None,
) -> str:
    """最终无工具 Provider Turn 的明确输出契约，不包含原始上游响应。"""
    summaries = [item for item in tool_summaries if isinstance(item, dict)]
    grounded = [item for item in (grounded_tool_summaries or tool_summaries) if isinstance(item, dict)]
    counts = [int(item.get("result_count") or 0) for item in summaries if "result_count" in item]
    matches = _tool_matches(summaries)
    grounded_matches = _tool_matches(grounded)
    brands = {str(item.get("brand")).strip() for item in matches if item.get("brand")}
    if counts and max(counts) == 0:
        evidence_rule = "当前这轮商品工具没有查到结果：只说明暂未查到或信息不足，并请客户补充品牌、系列、完整型号或图片；不得举出任何未出现的品牌或系列。"
    elif len(brands) > 1:
        evidence_rule = "当前这轮结果涉及多个品牌或系列：请客户补充或确认品牌、系列，不得随机选择其中一个。"
    else:
        evidence_rule = "具体品牌、系列和型号只能引用客户已明确提供的内容或当前会话中已验证的商品工具结果。"
    if grounded_matches and not summaries:
        evidence_rule += " 当前没有新工具结果时，也只能沿用当前会话里已经验证过的商品依据。"
    return (
        "现在是最终回复轮，不再调用工具。只输出可直接发送给客户的自然中文纯文本：不要 Markdown、JSON、链接、代码块、"
        "工具名、商品 ID、内部字段、未经报价工具确认的价格、成本、库存数字或实现说明。最多展示 3 个已验证商品，每个商品最多两行说明；"
        "不得从商品名称、重量、线床或规格自行推断手感、旋转、力量、控球、适用人群或推荐理由；查询结果有上限时用‘本次先列出’表述，不得声称只有这些商品。"
        "可用性、成交价和发货均需人工确认。"
        + evidence_rule
    )


def validate_final_chat_reply(
    value: Any,
    *,
    confirmed_user_messages: Iterable[str],
    tool_summaries: Iterable[dict[str, Any]],
    grounded_tool_summaries: Iterable[dict[str, Any]] | None = None,
    price_intent: bool = False,
    pricing_quote: dict[str, Any] | None = None,
    max_length: int = MAX_CHAT_REPLY_LENGTH,
) -> str:
    """验证事实来源后返回已规范化的最终聊天文本。"""
    raw = str(value or "").strip()
    if not raw:
        raise ChatReplyValidationError("CHAT_REPLY_EMPTY")
    if _JSON_RE.match(raw):
        raise ChatReplyValidationError("CHAT_REPLY_STRUCTURED_OUTPUT")
    text = normalize_chat_plain_text(raw, max_length=max_length)
    if not text:
        raise ChatReplyValidationError("CHAT_REPLY_EMPTY")
    lowered = text.casefold()
    internal_marker = next((marker for marker in _FORBIDDEN_MARKERS if marker in lowered), None)
    if internal_marker:
        # Never persist the protected fragment itself.  The stable rule code is
        # sufficient evidence for this fail-closed class.
        raise ChatReplyValidationError("CHAT_REPLY_INTERNAL_CONTENT", check_object="候选回复内部字段")
    unsafe_promise = next((promise for promise in _UNSAFE_PROMISES if promise in text), None)
    if unsafe_promise:
        raise ChatReplyValidationError("CHAT_REPLY_UNSAFE_PROMISE", evidence=unsafe_promise, check_object="候选回复承诺")
    unsupported_claim = next((claim for claim in _UNSUPPORTED_PRODUCT_CLAIMS if claim in text), None)
    if unsupported_claim:
        raise ChatReplyValidationError("CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM", evidence=unsupported_claim, check_object="候选回复商品声明")

    summaries = [item for item in tool_summaries if isinstance(item, dict)]
    grounded_summaries = [item for item in (grounded_tool_summaries or tool_summaries) if isinstance(item, dict)]
    # A fresh tool result is the fact boundary for the current answer.  Older
    # categories/products may help the Provider choose arguments, but cannot
    # ground extra brands, models or availability claims omitted by this run.
    current_has_facts = any(
        _tool_matches([summary]) or isinstance(summary.get("categories"), list)
        for summary in summaries
    )
    fact_summaries = list(summaries if current_has_facts else grounded_summaries)
    if current_has_facts:
        current_product_ids = {
            str(row.get("product_id"))
            for row in _tool_matches(summaries)
            if row.get("product_id")
        }
        if current_product_ids:
            for historical in grounded_summaries:
                matching = [
                    row for row in _tool_matches([historical])
                    if str(row.get("product_id")) in current_product_ids
                ]
                if matching:
                    fact_summaries.append({"products": matching})
    evidence = "\n".join(str(item or "") for item in confirmed_user_messages)
    for match in _tool_matches(fact_summaries):
        evidence += "\n" + " ".join(
            str(match.get(key) or "")
            for key in (
                "title", "brand", "model_or_sku", "category_path",
                "availability_state", "specification", "description",
            )
        )
    for summary in fact_summaries:
        categories = summary.get("categories")
        if not isinstance(categories, list):
            continue
        for category in categories:
            if isinstance(category, dict):
                evidence += "\n" + " ".join(
                    str(category.get(key) or "")
                    for key in ("category_name", "path")
                )
    known_ascii = {token.casefold() for token in _ASCII_ENTITY_RE.findall(evidence)}
    for token in _ASCII_ENTITY_RE.findall(text):
        normalized = token.casefold()
        if _WEAK_ENTITY_RE.match(token) or normalized in {"html", "json", "sku", "id", "model"}:
            continue
        if normalized not in known_ascii:
            raise ChatReplyValidationError("CHAT_REPLY_UNGROUNDED_ENTITY", evidence=token, check_object="品牌、型号或 SKU")

    availability_states = {
        str(match.get("availability_state") or "")
        for match in _tool_matches(fact_summaries)
    }
    if any(claim in text for claim in ("有货", "有现货", "现货", "在售")) and "in_stock" not in availability_states:
        availability_claim = next((claim for claim in ("有货", "有现货", "现货", "在售") if claim in text), None)
        raise ChatReplyValidationError("CHAT_REPLY_UNSUPPORTED_AVAILABILITY", evidence=availability_claim, check_object="库存声明")

    if _displayed_grounded_product_count(text, fact_summaries) > MAX_DISPLAYED_PRODUCTS:
        raise ChatReplyValidationError("CHAT_REPLY_TOO_MANY_PRODUCTS")

    counts = [int(item.get("result_count") or 0) for item in summaries if "result_count" in item]
    if counts and max(counts) == 0:
        # 零结果时不能借模型自己的猜测补出英文品牌/系列；上面的实体校验覆盖此类情况。
        if not any(word in text for word in ("补充", "图片", "品牌", "系列", "型号", "暂未查到", "信息不足")):
            raise ChatReplyValidationError("CHAT_REPLY_ZERO_RESULT_NOT_CLARIFIED")
    brands = {str(item.get("brand")).strip() for item in _tool_matches(summaries) if item.get("brand")}
    if len(brands) > 1 and not any(word in text for word in ("品牌", "系列", "确认", "补充")):
        raise ChatReplyValidationError("CHAT_REPLY_AMBIGUOUS_RESULT")
    try:
        QuoteBoundOutputValidator.validate(text, price_intent=price_intent, quote=pricing_quote)
    except PricingError as exc:
        raise ChatReplyValidationError(exc.code) from exc
    return text

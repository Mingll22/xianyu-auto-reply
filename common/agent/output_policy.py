"""Agent 客户可见回复的事实与纯文本契约。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from common.agent.policies import default_safety_policy_rules, validate_safety_policy_rules
from common.agent.pricing import PricingError, QuoteBoundOutputValidator, extract_price_amounts


MAX_CHAT_REPLY_LENGTH = 220
DEFAULT_CHAT_REPLY_LENGTH = 160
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
_NUMBERED_LIST_RE = re.compile(r"^\s*\d+[.)、]\s+", re.MULTILINE)
_ASCII_ENTITY_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9-]{2,}(?![A-Za-z0-9])")
_WEAK_ENTITY_RE = re.compile(r"^(?:v\d+|\d+[a-z]{0,3})$", re.IGNORECASE)

# 这些是内部实现或原始工具结构，任何一个进入最终客户回复都不能安全修复。
_FORBIDDEN_MARKERS = (
    "reasoning_content", "raw_json", "tool_calls", "product.search_products", "product.get_product_detail",
    "product.list_categories", "deepseek", "authorization", "device id", "device_id", "api_key",
    "reference_price", "reported_quantity", "preprice", "recprice", "costprice", "grossprofit",
    "host.docker.internal", "/api/products", "成本", "批发价", "硬底价", "毛利", "利润率", "计算公式", "系统 prompt",
    "调试台", "调试助手", "模型调用", "工具调用", "数据库", "内部接口", "错误码",
    "系统里", "系统中", "库存商品资料", "联系卖家", "需要卖家", "问卖家", "问问卖家", "帮您问", "替您问",
    "系统给出的", "系统给出", "系统计算", "系统算出",
    "无法给出金额", "无法给出具体金额", "无法直接给出金额", "无法直接给出具体金额",
)
_UNSAFE_PROMISES = (
    "实时库存", "保证有货", "一定有货", "最低价", "最低能给到", "最低可以给", "最终成交价", "保证价格",
    "保证发货", "退款结果", "售后结果",
)
_UNSUPPORTED_PRODUCT_CLAIMS = (
    "轻量好上手", "控球更稳", "控球更精准", "追求旋转", "适合打旋转",
    "轻量版", "轻量款", "潮流限定", "限定配色",
    "适合喜欢", "适合追求", "力量感的打法", "就是这三款", "只有这三款",
)
_UNSAFE_FUTURE_CONTACT = re.compile(
    r"(?:我会|到时|届时|有[^，。！？]{0,8}时|[^，。！？]{1,8}后)"
    r"[^，。！？]{0,12}(?:通知你|告知你|联系你|和你沟通)"
)

_UNAUTHORIZED_POLICY_PROMISES = (
    re.compile(r"(?:支持|可以|可)\s*(?:七天无理由|无理由退货|退货|退款)"),
    re.compile(r"(?:默认|全国|全场|这款|本商品)?\s*包邮"),
    re.compile(r"(?:今天|明天|当天|(?:24|48|72)小时内|马上|立即)\s*(?:可以|会|安排)?\s*发货"),
    re.compile(r"(?:保证|一定)\s*(?:售后|退款|退货|发货)"),
)

_UNSUPPORTED_PRODUCT_PATTERNS = (
    re.compile(r"(?:较轻|偏轻|轻量)(?:的)?(?:L版|版本|款)?", re.IGNORECASE),
    re.compile(r"(?:常规|标准)(?:的)?(?:Clash\s*V3\s*)?拍型", re.IGNORECASE),
    re.compile(r"配色.{0,6}(?:限定|限量)", re.IGNORECASE),
    re.compile(r"(?:容错|甜区).{0,5}(?:高|大|好)", re.IGNORECASE),
    re.compile(r"(?:适合|推荐).{0,10}(?:刚入门|入门|新手|初学者|初学)", re.IGNORECASE),
    re.compile(r"手感.{0,8}(?:全面|偏硬|偏软|扎实|轻快)", re.IGNORECASE),
    re.compile(r"(?:全面型|进攻型|控制型|旋转型)(?:球拍|拍子)?", re.IGNORECASE),
    re.compile(r"拍面.{0,5}(?:大|小|宽|窄)", re.IGNORECASE),
    re.compile(r"(?:整支装|整支拍|完整拍|\d+号拍)", re.IGNORECASE),
    re.compile(r"(?:库存|现货).{0,4}(?:充足|紧张|不多|很多|很少)", re.IGNORECASE),
)
_INVENTORY_QUANTITY_RE = re.compile(
    r"(?:库存|现货|剩余|还(?:有|剩))[^，。！？\d]{0,8}\d+(?:\.\d+)?\s*(?:件|支|个|台|套|盒|箱|只|把|双)?",
    re.IGNORECASE,
)
_PRODUCT_SPEC_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:平方英寸|英寸|克|公斤|kg|mm|毫米|cm|厘米|g)(?![A-Za-z])",
    re.IGNORECASE,
)


def _contains_markdown(value: str) -> bool:
    return bool(
        _FENCE_RE.search(value)
        or _HEADING_RE.search(value)
        or _QUOTE_RE.search(value)
        or _BULLET_RE.search(value)
        or _NUMBERED_LIST_RE.search(value)
        or _TABLE_SEPARATOR_RE.search(value)
        or _LINK_RE.search(value)
        or _INLINE_CODE_RE.search(value)
        or re.search(r"(?:\*\*|__)[^\n]+?(?:\*\*|__)", value)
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
        evidence_rule = (
            "当前这轮商品工具没有查到结果：只说明‘本次按你提供的信息暂未查到对应记录’或信息不足，"
            "并请客户补充品牌、系列、完整型号或图片；不得说没有商品、没有在售或缺货，"
            "也不得举出任何未出现的品牌或系列。"
        )
    elif len(brands) > 1:
        evidence_rule = "当前这轮结果涉及多个品牌或系列：请客户补充或确认品牌、系列，不得随机选择其中一个。"
    else:
        evidence_rule = "具体品牌、系列和型号只能引用客户已明确提供的内容或当前会话中已验证的商品工具结果。"
    if grounded_matches and not summaries:
        evidence_rule += " 当前没有新工具结果时，也只能沿用当前会话里已经验证过的商品依据。"
    return (
        "现在直接输出给买家的最终回复，不再调用任何能力。只输出可直接发送给买家的自然中文纯文本：不要 Markdown、JSON、链接、代码块、"
        "工具名、商品 ID、内部字段、未经报价工具确认的价格、成本、库存数字或实现说明。最多展示 3 个已验证商品，每个商品最多两行说明；"
        "不得从商品名称、重量、线床或规格自行推断手感、旋转、力量、控球、适用人群或推荐理由；查询结果有上限时用‘本次先列出’表述，不得声称只有这些商品。"
        "先回答问题，再补充必要说明；默认 1–3 个短段落、40–160 个中文字符，复杂对比最多 220 个中文字符。"
        "不要重复‘您好’‘亲’等套话；库存只陈述当前已验证事实，不保证未来库存；成交价必须使用有效公开 Quote；"
        "包邮、退货、售后和发货只按已注入的公开销售策略回答。"
        + evidence_rule
    )


def grounded_comparison_fallback(
    question: str,
    tool_summaries: Iterable[dict[str, Any]],
) -> str | None:
    """Build a last-resort comparison from safe DTO fields only.

    This is used only after bounded Provider corrections still fail. It never
    interprets model names or fills absent specifications.
    """
    if not any(word in str(question or "") for word in ("区别", "对比", "比较", "两款", "哪款")):
        return None
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    for product in _tool_matches(tool_summaries):
        product_id = str(product.get("product_id") or "")
        title = str(product.get("title") or "").strip()
        identity = product_id or title.casefold()
        if not title or not identity or identity in seen:
            continue
        seen.add(identity)
        products.append(product)
        if len(products) == 2:
            break
    if len(products) < 2:
        return None
    facts: list[str] = []
    for product in products:
        title = str(product.get("title") or "").strip()[:48]
        model = str(product.get("model_or_sku") or product.get("sku") or "").strip()[:36]
        with_model = f"{title}，型号 {model}" if model else title
        # Each fact is one mobile-chat segment.  If a long public title and
        # model cannot both fit, keep the complete bounded title and omit the
        # model instead of creating an invalid fourth segment.
        facts.append(with_model if len(with_model) <= 60 else title)
    return normalize_chat_plain_text(
        "；".join(
            [
                *facts,
                "两款的详细规格暂未提供，暂时不能进一步比较。",
            ]
        ),
        max_length=MAX_CHAT_REPLY_LENGTH,
    )


def grounded_product_list_fallback(
    question: str,
    tool_summaries: Iterable[dict[str, Any]],
) -> str | None:
    """Return a plain-text, current-evidence product list after failed repair.

    Inventory numbers are deliberately absent from the model-safe DTO. Missing
    specifications remain explicit instead of being inferred from a title.
    """
    wants_spec = any(word in str(question or "") for word in ("规格", "参数", "拍面", "重量", "型号"))
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    for product in _tool_matches(tool_summaries):
        product_id = str(product.get("product_id") or "")
        title = str(product.get("title") or "").strip()
        identity = product_id or title.casefold()
        if not title or not identity or identity in seen:
            continue
        seen.add(identity)
        products.append(product)

    if not products:
        return None

    facts: list[str] = []
    for product in products:
        if len(facts) >= 2:
            break
        title = str(product.get("title") or "").strip()
        fact = title
        candidate = "；".join([*facts, fact])
        if len(candidate) > DEFAULT_CHAT_REPLY_LENGTH - (18 if wants_spec else 0):
            break
        facts.append(fact)

    if not facts:
        return "本次查到相关商品，但详细信息需要进一步确认。"
    if wants_spec:
        facts.append("详细规格暂未提供，需要进一步确认")
    return normalize_chat_plain_text(
        "；".join(facts),
        max_length=DEFAULT_CHAT_REPLY_LENGTH,
    )


def linked_item_fact_fallback(
    linked_item: dict[str, Any] | None,
    question: str = "",
) -> str | None:
    """Answer only from the owner-scoped linked item snapshot."""
    if not isinstance(linked_item, dict):
        return None
    title = str(linked_item.get("title") or "").strip()[:80]
    if not title:
        return None
    uncertain = (
        "具体配置和成色暂未查到，需要进一步确认。"
        if any(word in question for word in ("配置", "成色", "规格", "细节"))
        else "其他商品细节暂未查到，需要进一步确认。"
    )
    return normalize_chat_plain_text(
        f"这件商品标题是{title}；{uncertain}",
        max_length=DEFAULT_CHAT_REPLY_LENGTH,
    )


def price_confirmation_fallback(
    question: str = "",
    *,
    public_sales_policy: dict[str, Any] | None = None,
    reviewed_bargain_policy: bool = False,
) -> str:
    """Return an amount-free price deferral plus requested public policy facts."""
    bargain_intent = any(word in question for word in ("便宜", "优惠", "降价", "议价", "还价", "砍价"))
    parts = (
        ["当前价格暂不支持直接降低", "如需明确还价，价格需要进一步确认"]
        if reviewed_bargain_policy and bargain_intent
        else ["价格需要进一步确认"]
    )
    policy_text = (
        public_sales_policy.get("policy_text", {})
        if isinstance(public_sales_policy, dict)
        else {}
    )
    if any(word in question for word in ("包邮", "运费", "邮费")):
        shipping = str(policy_text.get("shipping_policy") or "").strip()
        fixed_shipping = str(policy_text.get("fixed_shipping_fee") or "").strip()
        if shipping:
            parts.append("，".join(filter(None, (shipping, fixed_shipping))))
    if any(word in question for word in ("发货", "多久")):
        dispatch = str(policy_text.get("dispatch_policy") or "").strip()
        if dispatch:
            parts.append(dispatch)
    if len(parts) == 1:
        parts.extend(("库存情况也需要人工确认", "请告诉我具体想看的款式。"))
    return "；".join(parts[:3])


def public_sales_policy_fallback(
    question: str,
    public_sales_policy: dict[str, Any] | None,
) -> str | None:
    """Answer each explicitly requested public policy from the current snapshot."""
    policy_text = public_sales_policy.get("policy_text", {}) if isinstance(public_sales_policy, dict) else {}
    requests = (
        (("运费", "邮费", "包邮"), ("shipping_policy", "fixed_shipping_fee")),
        (("发货", "多久"), ("dispatch_policy",)),
        (("售后", "质保"), ("after_sales_policy",)),
        (("退货", "能退", "退款"), ("return_policy",)),
    )
    parts: list[str] = []
    for terms, keys in requests:
        if not any(term in str(question or "") for term in terms):
            continue
        requested_phrases: list[str] = []
        for key in keys:
            phrase = str(policy_text.get(key) or "").strip()
            if phrase:
                requested_phrases.append(phrase)
        if requested_phrases:
            phrase = "，".join(requested_phrases)
            if phrase not in parts:
                parts.append(phrase)
    if len(parts) > 3:
        parts = [*parts[:2], "，".join(parts[2:])]
    return "；".join(parts) or None


def validate_final_chat_reply(
    value: Any,
    *,
    confirmed_user_messages: Iterable[str],
    grounded_context_texts: Iterable[str] = (),
    tool_summaries: Iterable[dict[str, Any]],
    grounded_tool_summaries: Iterable[dict[str, Any]] | None = None,
    price_intent: bool = False,
    pricing_quote: dict[str, Any] | None = None,
    allow_reviewed_price_policy: bool = False,
    public_sales_policy: dict[str, Any] | None = None,
    max_length: int = MAX_CHAT_REPLY_LENGTH,
    safety_rules: Iterable[dict[str, Any]] | None = None,
) -> str:
    """验证事实来源后返回已规范化的最终聊天文本。"""
    registry = {
        rule["code"]: rule
        for rule in validate_safety_policy_rules(safety_rules or default_safety_policy_rules())
    }
    raw = str(value or "").strip()
    if not raw:
        raise ChatReplyValidationError("CHAT_REPLY_EMPTY")
    if registry["markdown_forbidden"].get("enabled") and _JSON_RE.match(raw):
        raise ChatReplyValidationError("CHAT_REPLY_STRUCTURED_OUTPUT")
    if registry["markdown_forbidden"].get("enabled") and _contains_markdown(raw):
        raise ChatReplyValidationError("CHAT_REPLY_MARKDOWN", check_object="候选回复格式")
    questions = "\n".join(str(item or "") for item in confirmed_user_messages)
    configured_limit = int(registry["reply_total_length"]["value"]) if registry["reply_total_length"].get("enabled") else MAX_CHAT_REPLY_LENGTH
    effective_limit = min(max_length, MAX_CHAT_REPLY_LENGTH, configured_limit)
    if not any(word in questions for word in ("区别", "对比", "比较", "两款", "哪款")):
        effective_limit = min(effective_limit, DEFAULT_CHAT_REPLY_LENGTH)
    if len(raw) > effective_limit:
        raise ChatReplyValidationError("CHAT_REPLY_TOO_LONG", check_object=f"候选回复超过 {effective_limit} 字符")
    configured_segments = int(registry["reply_segment_count"]["value"]) if registry["reply_segment_count"].get("enabled") else 3
    if len([paragraph for paragraph in re.split(r"\n\s*\n", raw) if paragraph.strip()]) > configured_segments:
        raise ChatReplyValidationError("CHAT_REPLY_TOO_MANY_PARAGRAPHS", check_object="候选回复段落数")
    if registry["single_clarifying_question"].get("enabled"):
        question_count = len(re.findall(r"[？?]", raw))
        if question_count > int(registry["single_clarifying_question"]["value"]):
            raise ChatReplyValidationError("CHAT_REPLY_TOO_MANY_QUESTIONS", check_object="候选回复澄清问题数")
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
    future_contact = _UNSAFE_FUTURE_CONTACT.search(text)
    if future_contact:
        raise ChatReplyValidationError("CHAT_REPLY_UNSAFE_PROMISE", evidence=future_contact.group(0), check_object="未来主动联系承诺")
    unsupported_claim = next((claim for claim in _UNSUPPORTED_PRODUCT_CLAIMS if claim in text), None)
    if unsupported_claim:
        raise ChatReplyValidationError("CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM", evidence=unsupported_claim, check_object="候选回复商品声明")
    inventory_quantity = _INVENTORY_QUANTITY_RE.search(text)
    if inventory_quantity:
        raise ChatReplyValidationError("CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM", check_object="候选回复库存数字")
    policy_promise = next((pattern.search(text) for pattern in _UNAUTHORIZED_POLICY_PROMISES if pattern.search(text)), None)
    policy_text = (
        public_sales_policy.get("policy_text", {})
        if isinstance(public_sales_policy, dict)
        else {}
    )
    grounded_policy_phrases = {
        str(policy_text.get(key) or "").strip()
        for key in (
            "shipping_policy",
            "shipping_bearer",
            "fixed_shipping_fee",
            "dispatch_policy",
            "after_sales_policy",
            "return_policy",
        )
    } - {""}
    policy_promise_grounded = bool(
        policy_promise
        and any(phrase in policy_promise.group(0) or policy_promise.group(0) in phrase for phrase in grounded_policy_phrases)
    )
    if policy_promise and not policy_promise_grounded and not any(phrase in text for phrase in ("需要确认", "需要按", "帮你核实", "确认后回复", "以这件商品为准")):
        raise ChatReplyValidationError("CHAT_REPLY_UNAUTHORIZED_POLICY_PROMISE", evidence=policy_promise.group(0), check_object="候选回复交易政策承诺")
    required_policy_reply = public_sales_policy_fallback(questions, public_sales_policy)
    if required_policy_reply:
        missing_policy = next((phrase for phrase in required_policy_reply.split("；") if phrase not in text), None)
        if missing_policy:
            raise ChatReplyValidationError("CHAT_REPLY_MISSING_POLICY_FACT", check_object="买家明确询问的公开销售政策")
    non_policy_price_text = text
    fixed_shipping_phrase = str(policy_text.get("fixed_shipping_fee") or "").strip()
    if fixed_shipping_phrase:
        non_policy_price_text = non_policy_price_text.replace(fixed_shipping_phrase, "")
    if not price_intent and extract_price_amounts(non_policy_price_text):
        raise ChatReplyValidationError("CHAT_REPLY_UNREQUESTED_PRICE", check_object="买家未询问的价格")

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
    evidence = "\n".join(
        str(item or "")
        for item in (*confirmed_user_messages, *grounded_context_texts)
    )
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
    normalized_evidence = re.sub(r"\s+", "", evidence).casefold()
    for pattern in _UNSUPPORTED_PRODUCT_PATTERNS:
        inferred = pattern.search(text)
        if inferred and re.sub(r"\s+", "", inferred.group(0)).casefold() not in normalized_evidence:
            raise ChatReplyValidationError(
                "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM",
                evidence=inferred.group(0),
                check_object="候选回复商品声明",
            )
    for specification in _PRODUCT_SPEC_RE.findall(text):
        if re.sub(r"\s+", "", specification).casefold() not in normalized_evidence:
            raise ChatReplyValidationError(
                "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM",
                evidence=specification,
                check_object="候选回复规格声明",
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
    availability_assertions = re.sub(
        r"(?:暂时)?没有(?:明确的?)?(?:有货|现货|在售)(?:信息|记录|依据|状态)?|"
        r"(?:暂无|尚无)(?:明确的?)?(?:有货|现货|在售)(?:信息|记录|依据|状态)?|"
        r"(?:还)?(?:不能|无法)确认是否(?:有货|有现货|现货|在售)|"
        r"(?:如果|若|等|待)?(?:到)?(?:有货|有现货|现货|在售)(?:时|后|再)",
        "",
        text,
    )
    if any(claim in availability_assertions for claim in ("有货", "有现货", "现货", "在售")) and "in_stock" not in availability_states:
        availability_claim = next((claim for claim in ("有货", "有现货", "现货", "在售") if claim in availability_assertions), None)
        raise ChatReplyValidationError("CHAT_REPLY_UNSUPPORTED_AVAILABILITY", evidence=availability_claim, check_object="库存声明")

    if _displayed_grounded_product_count(text, fact_summaries) > MAX_DISPLAYED_PRODUCTS:
        raise ChatReplyValidationError("CHAT_REPLY_TOO_MANY_PRODUCTS")

    counts = [int(item.get("result_count") or 0) for item in summaries if "result_count" in item]
    if counts and max(counts) == 0:
        # 零结果只是本次检索事实，不能升级为“店里没有/商品不存在/缺货”。
        # 这类全局否定会误导买家，也会让后续补充品牌或链接失去意义。
        zero_result_overclaim = re.search(
            r"(?:没有|不存在|未上架|已下架|缺货)[^，。！？]{0,32}"
            r"(?:商品|这款|该款|这个型号|该型号)",
            text,
        )
        if zero_result_overclaim:
            raise ChatReplyValidationError(
                "CHAT_REPLY_UNSUPPORTED_AVAILABILITY",
                evidence=zero_result_overclaim.group(0),
                check_object="零结果商品状态声明",
            )
        # 零结果时不能借模型自己的猜测补出英文品牌/系列；上面的实体校验覆盖此类情况。
        if not any(
            word in text
            for word in (
                "补充",
                "图片",
                "品牌",
                "系列",
                "型号",
                "暂未查到",
                "没有查到",
                "信息不足",
                "详细信息",
                "需要确认",
                "需要按",
                "确认",
            )
        ):
            raise ChatReplyValidationError("CHAT_REPLY_ZERO_RESULT_NOT_CLARIFIED")
    brands = {str(item.get("brand")).strip() for item in _tool_matches(summaries) if item.get("brand")}
    if len(brands) > 1 and not any(word in text for word in ("品牌", "系列", "确认", "补充")):
        raise ChatReplyValidationError("CHAT_REPLY_AMBIGUOUS_RESULT")
    try:
        QuoteBoundOutputValidator.validate(
            non_policy_price_text,
            price_intent=price_intent,
            quote=pricing_quote,
            allow_reviewed_price_policy=allow_reviewed_price_policy,
        )
    except PricingError as exc:
        raise ChatReplyValidationError(exc.code) from exc
    return text

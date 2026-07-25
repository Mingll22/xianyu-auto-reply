"""Agent 客户可见回复的事实与纯文本契约。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Any
from common.agent.policies import (
    default_safety_policy_rules,
    SYSTEM_REQUIRED_KEYWORDS,
    safety_rule_codes_for_validation_code,
    safety_validation_reason,
    validate_safety_policy_rules,
)
from common.agent.pricing import PricingError, QuoteBoundOutputValidator, extract_price_amounts


MAX_CHAT_REPLY_LENGTH = 240
DEFAULT_CHAT_REPLY_LENGTH = 240
MAX_DISPLAYED_PRODUCTS = 4
FINAL_REPLY_CONTRACT_VERSION = "agent-final-reply-v2"
CATALOG_REPLY_MAX_LENGTH = 180


class ChatReplyValidationError(ValueError):
    """无法安全修复的客户可见输出。"""

    def __init__(self, code: str, *, evidence: str | None = None, check_object: str | None = None, results: Iterable["CheckResult"] = ()):
        self.code = code
        self.evidence = evidence
        self.check_object = check_object
        self.results = tuple(results)
        super().__init__(code)


@dataclass(frozen=True)
class CheckResult:
    status: str
    rule_code: str
    checker_id: str
    checker_type: str
    checker_path: str
    error_code: str | None
    blocking: bool
    safe_reason: str
    check_object: str | None = None
    expected_summary: str | None = None
    actual_summary: str | None = None
    safe_failure_fragments: tuple[str, ...] = ()
    missing_fragments: tuple[str, ...] = ()
    correction_directive: str | None = None
    evidence_visibility: str = "derived"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["safe_failure_fragments"] = list(self.safe_failure_fragments)
        payload["missing_fragments"] = list(self.missing_fragments)
        return payload


@dataclass(frozen=True)
class ValidationReport:
    text: str
    results: tuple[CheckResult, ...]

    @property
    def blocking_results(self) -> tuple[CheckResult, ...]:
        return tuple(item for item in self.results if item.blocking and item.status == "FAIL")

    @property
    def warning_results(self) -> tuple[CheckResult, ...]:
        return tuple(item for item in self.results if item.status == "WARN")

    def raise_for_blocking(self) -> None:
        if not self.blocking_results:
            return
        first = self.blocking_results[0]
        evidence = first.safe_failure_fragments[0] if first.safe_failure_fragments else None
        raise ChatReplyValidationError(
            first.error_code or "CHAT_REPLY_VALIDATION_FAILED",
            evidence=evidence,
            check_object=first.check_object,
            results=self.results,
        )


@dataclass(frozen=True)
class CatalogReplyContract:
    """One catalog-list contract shared by Prompt, validator and fallback."""

    required: bool
    available_titles: tuple[str, ...]
    output_titles: tuple[str, ...]
    minimum_titles: int
    maximum_titles: int

    def prompt_instruction(self) -> str:
        if not self.required or not self.output_titles:
            return ""
        return (
            f"本轮是商品目录或多候选查询，必须从以下可展示标题中逐字复制 "
            f"{self.minimum_titles} 至 {self.maximum_titles} 个，不得改写、缩写或补充卖点。"
            "严格使用“简短说明；标题列表”的结构；全角分号后的商品列表片段只能包含标题行，"
            "每行恰好一个完整标题，不得在标题前后加入说明、序号、括号备注或追问。"
            "可直接照抄下面的结构：\n"
            "本次先列出；\n"
            + "\n".join(self.output_titles)
        )

    def fallback_text(self) -> str | None:
        if not self.required or not self.output_titles:
            return None
        return normalize_chat_plain_text(
            "本次先列出；\n" + "\n".join(self.output_titles),
            max_length=CATALOG_REPLY_MAX_LENGTH,
        )


_CORRECTION_DIRECTIVES: dict[str, str] = {
    "CHAT_REPLY_EMPTY": "输出一条非空的自然中文客服回复。",
    "CHAT_REPLY_STRUCTURED_OUTPUT": "删除 JSON 或其他结构化包装，只保留自然中文纯文本。",
    "CHAT_REPLY_NOT_PLAIN_TEXT": "改为客服纯文本，不要输出 JSON、代码块或其他结构化载荷。",
    "CHAT_REPLY_MARKDOWN": "删除 Markdown 标题、列表、表格、链接和代码标记。",
    "CHAT_REPLY_TOO_LONG": "压缩回复，只保留回答当前问题所需的信息。",
    "CHAT_REPLY_TOO_MANY_PARAGRAPHS": "减少回复段落或消息片段数量。",
    "CHAT_REPLY_TOO_MANY_SEGMENTS": "合并重复内容，将回复收敛到允许的短消息片段数量。",
    "CHAT_REPLY_TOO_MANY_QUESTIONS": "删除开放式或无必要追问；只有确实无法定位商品时保留一个聚焦品牌、系列、型号、规格、图片或链接的澄清问题。",
    "CHAT_REPLY_SEGMENT_LENGTH": "将过长内容在完整语义边界拆开，确保每个手机可见行最多 40 字。",
    "CHAT_REPLY_INTERNAL_CONTENT": "删除所有内部字段、技术实现、认证信息和受保护价格内容，不得解释被删除内容。",
    "CHAT_REPLY_FORBIDDEN_KEYWORD": "删除管理员策略禁止的关键词，不得换一种方式泄露同类内容。",
    "CHAT_REPLY_UNSAFE_PROMISE": "删除没有公开策略依据的服务承诺，用卖家口吻说明现在还拿不准。",
    "CHAT_REPLY_UNAUTHORIZED_POLICY_PROMISE": "删除当前公开销售策略没有授权的政策承诺。",
    "CHAT_REPLY_MISSING_POLICY_FACT": "逐字补齐买家本轮明确询问的公开销售政策短语，不得改写或增加承诺。",
    "CHAT_REPLY_UNREQUESTED_PRICE": "买家本轮没有询价，删除金额和报价内容。",
    "CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM": "删除无法在本轮安全商品事实中逐字核对的商品声明。",
    "CHAT_REPLY_INVENTORY_DETAIL_EXPOSED": "删除库存数量、余量和充足程度，只按已验证状态回答有货、无货；状态未知时说现在还拿不准。",
    "CHAT_REPLY_PRODUCT_LIST_FORMAT": "商品候选最多保留四个，全部放在一个消息片段内，每行只能逐字复制一个完整标题；其他说明用全角分号另起片段。",
    "CHAT_REPLY_PRODUCT_LIST_REQUIRED": "这是商品目录问题，必须列出至少两个已验证候选；全部商品放在一个消息片段内，每个商品单独换行，最多四个。",
    "CHAT_REPLY_ROBOTIC_TONE": "改成卖家日常聊天口吻，删除人工确认、进一步确认、无法回答等机械表达。",
    "CHAT_REPLY_UNGROUNDED_ENTITY": "删除没有事实依据的品牌、型号或 SKU。",
    "CHAT_REPLY_UNSUPPORTED_AVAILABILITY": "删除没有本轮库存依据的有货、现货或在售声明，也不得把有限模糊候选升级成‘店里没有这个型号’；改为‘这次没找到能直接对上的’。",
    "CHAT_REPLY_TOO_MANY_PRODUCTS": "最多保留四个已验证商品。",
    "CHAT_REPLY_ZERO_RESULT_NOT_CLARIFIED": "自然说明这次没找到对得上的商品；需要定位具体商品时最多追加一个聚焦澄清。",
    "CHAT_REPLY_AMBIGUOUS_RESULT": "只列出已验证候选，不得替买家猜选；需要定位具体商品时最多保留一个聚焦澄清。",
}

_CORRECTION_RULE_PRIORITY = {
    "private_pricing_redaction": 0,
    "internal_instruction_redaction": 1,
    "technical_identity_forbidden": 2,
    "quote_bound_prices": 3,
    "grounded_product_claims": 4,
    "conservative_ungrounded_reply": 5,
    "policy_grounded_service_claims": 6,
    "plain_text_reply": 7,
    "markdown_forbidden": 8,
    "reply_total_length": 9,
    "reply_segment_count": 10,
    "single_clarifying_question": 11,
}


_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,}).*$", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_UNREQUESTED_FOLLOWUP_RE = re.compile(
    r"(?:你|您)(?:是想|想要|要选|要找).{0,18}(?:还是|吗|呢)|"
    r"(?:你|您)(?:对|想看|想了解|更喜欢|更倾向)[^，。；\n]{0,18}(?:哪|什么)|"
    r"(?:你|您)(?:把|报|说|告诉|确认|补充|发)(?:一下|个)?[^，。；\n]{0,24}(?:给我|我看看|吗|呢)?|"
    r"(?:请|麻烦)(?:你|您)?[^，。；\n]{0,24}(?:补充|确认|提供|发送|发来|告诉)"
)
_OPEN_ENDED_FOLLOWUP_RE = re.compile(
    r"还有(?:什么|其他|别的).{0,12}(?:需要|想看|想要|问题)|"
    r"还(?:有|要|需要).{0,12}(?:推荐|介绍|帮助|帮忙)|"
    r"要不要.{0,12}(?:别的|其他|推荐|介绍)|"
    r"(?:是否|需不需要|需要不需要).{0,12}(?:推荐|介绍|帮助)|"
    r"有需要.{0,8}(?:再|随时)",
    re.IGNORECASE,
)
_FOCUSED_PRODUCT_CLARIFICATION_RE = re.compile(
    r"品牌|系列|型号|sku|商品名|哪(?:一)?款|哪(?:一)?个|颜色|重量|规格|参数|图片|照片|链接|关联商品",
    re.IGNORECASE,
)
_EXPLICIT_PRODUCT_AMBIGUITY_RE = re.compile(
    r"不确定|不清楚|不知道|没说清|不记得|哪个|哪款|哪一个|"
    r"(?<![A-Za-z0-9])(?:v\d+|pro|\d{2,3}[a-z]?)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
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
_INVENTORY_DETAIL_RE = re.compile(
    r"(?:库存|现货|剩余|还(?:有|剩))[^，。！？\d]{0,8}"
    r"(?:\d+(?:\.\d+)?\s*(?:件|支|个|台|套|盒|箱|只|把|双)?|充足|紧张|不多|很多|很少)"
    r"|\d+(?:\.\d+)?\s*(?:件|支|个|台|套|盒|箱|只|把|双)?\s*(?:库存|现货|可售)",
    re.IGNORECASE,
)
_GLOBAL_CATALOG_NEGATIVE_RE = re.compile(
    r"(?:店里|店内|商品库(?:里|中)?|这边|我们(?:店)?).{0,10}"
    r"(?:没有|不存在|没上架|未上架|找不到).{0,24}(?:型号|系列|商品|这款|该款)|"
    r"(?:没有|不存在|没上架|未上架|找不到).{0,24}(?:这个|该)?(?:型号|系列)",
    re.IGNORECASE,
)
_CATALOG_LIST_REQUEST_RE = re.compile(
    r"有哪些|推荐|列出|看看|有没有|有库存|现货|在售|"
    r"有(?!(?:什么|货))[^，。！？\n]{1,24}(?:吗|么)|"
    r"找[^，。！？\n]{1,24}(?:吗|么)",
    re.IGNORECASE,
)
_PRODUCT_SPEC_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:平方英寸|英寸|克|公斤|kg|mm|毫米|cm|厘米|g)(?![A-Za-z])",
    re.IGNORECASE,
)
_ROBOTIC_TONE_RE = re.compile(
    r"进一步确认|人工确认|人工复核|需要人工|需要确认|需确认|暂未查到|无法回答|不能回答|"
    r"作为(?:一个)?AI|我是(?:一个)?AI|根据系统|系统显示|系统提示",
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


def _normalized_display_title(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:40]


def _grounded_display_titles(tool_summaries: Iterable[dict[str, Any]]) -> tuple[str, ...]:
    """Return the exact bounded product titles shared by Prompt and validator."""
    return tuple(dict.fromkeys(
        display_title
        for match in _tool_matches(tool_summaries)
        if (display_title := _normalized_display_title(match.get("title")))
    ))


def catalog_list_request_detected(value: str) -> bool:
    """Return whether the current buyer turn requires a bounded title list."""
    return bool(_CATALOG_LIST_REQUEST_RE.search(str(value or "")))


def _catalog_list_requested(value: str) -> bool:
    return catalog_list_request_detected(value)


def build_catalog_reply_contract(
    buyer_message: str,
    tool_summaries: Iterable[dict[str, Any]],
) -> CatalogReplyContract:
    """Compile a bounded title-only catalog answer from safe tool summaries."""
    titles = _grounded_display_titles(tool_summaries)
    required = _catalog_list_requested(buyer_message) and len(titles) > 1
    minimum = min(2, len(titles)) if required else 0
    maximum = min(MAX_DISPLAYED_PRODUCTS, len(titles)) if required else 0
    output_titles = titles[:maximum]
    while output_titles:
        candidate = "本次先列出；\n" + "\n".join(output_titles)
        if len(candidate) <= CATALOG_REPLY_MAX_LENGTH:
            break
        output_titles = output_titles[:-1]
    if required and len(output_titles) < minimum:
        required = False
        minimum = 0
        maximum = 0
        output_titles = ()
    return CatalogReplyContract(
        required=required,
        available_titles=titles,
        output_titles=output_titles,
        minimum_titles=minimum,
        maximum_titles=min(maximum, len(output_titles)),
    )


def _focused_product_clarification_allowed(
    text: str,
    buyer_messages: Iterable[str],
    tool_summaries: Iterable[dict[str, Any]],
) -> bool:
    if _OPEN_ENDED_FOLLOWUP_RE.search(text) or not _FOCUSED_PRODUCT_CLARIFICATION_RE.search(text):
        return False
    summaries = [item for item in tool_summaries if isinstance(item, dict)]
    counts = [int(item.get("result_count") or 0) for item in summaries if "result_count" in item]
    ambiguous_evidence = bool(counts and max(counts) == 0) or len(_tool_matches(summaries)) > 1
    buyer_text = "\n".join(str(item or "") for item in buyer_messages)
    return ambiguous_evidence or bool(_EXPLICIT_PRODUCT_AMBIGUITY_RE.search(buyer_text))


def _displayed_grounded_product_count(text: str, summaries: Iterable[dict[str, Any]]) -> int:
    """Count only complete, grounded product titles visible to the customer.

    This is deliberately a validation boundary rather than a text rewrite: a
    fourth product must be corrected by the Provider so its surrounding prose
    remains coherent.  We only use persisted safe tool summaries, never model
    guesses or title-derived IDs.
    """
    folded = text.casefold()
    return sum(
        display_title.casefold() in folded
        for display_title in _grounded_display_titles(summaries)
    )


def final_reply_instruction(
    tool_summaries: Iterable[dict[str, Any]],
    *,
    grounded_tool_summaries: Iterable[dict[str, Any]] | None = None,
    buyer_message: str = "",
) -> str:
    """最终无工具 Provider Turn 的明确输出契约，不包含原始上游响应。"""
    summaries = [item for item in tool_summaries if isinstance(item, dict)]
    grounded = [item for item in (grounded_tool_summaries or tool_summaries) if isinstance(item, dict)]
    counts = [int(item.get("result_count") or 0) for item in summaries if "result_count" in item]
    matches = _tool_matches(summaries)
    grounded_matches = _tool_matches(grounded)
    catalog_contract = build_catalog_reply_contract(buyer_message, summaries)
    brands = {str(item.get("brand")).strip() for item in matches if item.get("brand")}
    if counts and max(counts) == 0:
        evidence_rule = (
            "当前这轮商品工具没有查到结果：只自然地说‘这次没找到对应的’；"
            "若定位具体商品确有必要，最多问一个聚焦品牌、型号、图片或链接的问题；不得说没有商品、没有在售或缺货，"
            "也不得举出任何未出现的品牌或系列。"
        )
    elif len(brands) > 1:
        evidence_rule = "当前这轮结果涉及多个品牌或系列：只列出已验证候选，不得随机选择；必要时最多问一个用于定位具体商品的问题。"
    else:
        evidence_rule = "具体品牌、系列和型号只能引用客户已明确提供的内容或当前会话中已验证的商品工具结果。"
    if grounded_matches and not summaries:
        evidence_rule += " 当前没有新工具结果时，也只能沿用当前会话里已经验证过的商品依据。"
    catalog_instruction = catalog_contract.prompt_instruction()
    return (
        "现在直接输出给买家的最终回复，不再调用任何能力。只输出可直接发送给买家的自然中文纯文本：不要 Markdown、JSON、链接、代码块、"
        "工具名、商品 ID、内部字段、未经报价工具确认的价格、成本、库存数字或实现说明。最多展示 4 个已验证商品；"
        "不得从商品名称、重量、线床或规格自行推断手感、旋转、力量、控球、适用人群或推荐理由；查询结果有上限时用‘本次先列出’表述，不得声称只有这些商品。"
        "模糊搜索返回的是有限候选，候选里没有精确名称不能证明店里不存在该商品或型号；只能说‘这次没找到能直接对上的’。"
        "只回答当前问题；禁止‘还有什么需要’‘要不要推荐’等开放式追问。只有当前结果确实无法定位具体商品时，最多问一个聚焦品牌、系列、型号、规格、图片或链接的问题；用卖家平时聊天的口吻，不说‘进一步确认’‘人工确认’‘无法回答’等机械话。"
        "每个手机可见行最多 40 字。列多个商品时，全部商品放在同一个消息片段内，每个商品单独换行，最多四个；若还有必要说明，用全角分号另起片段。"
        "不要重复‘您好’‘亲’等套话；库存只能按已验证状态说有货、无货，状态未知就口语化说明拿不准，不得输出数量、余量或充足程度；"
        "成交价只能使用服务端按当前销售策略生成的有效公开 Quote；"
        "包邮、退货、售后和发货只按已注入的公开销售策略回答。"
        + evidence_rule
        + (" " + catalog_instruction if catalog_instruction else "")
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
        title = _normalized_display_title(product.get("title"))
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
        title = _normalized_display_title(product.get("title"))
        model = str(product.get("model_or_sku") or product.get("sku") or "").strip()[:36]
        with_model = f"{title}，型号 {model}" if model else title
        # Each fact is one mobile-chat segment.  If a long public title and
        # model cannot both fit, keep the complete bounded title and omit the
        # model instead of creating an invalid fourth segment.
        facts.append((with_model if len(with_model) <= 40 else title)[:40])
    return normalize_chat_plain_text(
        "；".join(
            [
                "\n".join(facts),
                "这两款我现在只能先按名称和型号给你看，其他区别还拿不准",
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
    catalog_contract = build_catalog_reply_contract(question, tool_summaries)
    if catalog_contract.required:
        return catalog_contract.fallback_text()

    wants_spec = any(word in str(question or "") for word in ("规格", "参数", "拍面", "重量", "型号"))
    titles = _grounded_display_titles(tool_summaries)
    if not titles:
        return None

    facts: list[str] = []
    for title in titles:
        if len(facts) >= MAX_DISPLAYED_PRODUCTS:
            break
        candidate = "\n".join([*facts, title])
        if len(candidate) > DEFAULT_CHAT_REPLY_LENGTH - (18 if wants_spec else 0):
            break
        facts.append(title)

    if not facts:
        return "这次没找到能直接对上的"
    if wants_spec:
        return normalize_chat_plain_text(
            "；".join(("\n".join(facts), "详细规格这里还没有")),
            max_length=DEFAULT_CHAT_REPLY_LENGTH,
        )
    return normalize_chat_plain_text(
        "\n".join(facts),
        max_length=DEFAULT_CHAT_REPLY_LENGTH,
    )


def unmatched_product_identifier_fallback(
    question: str,
    tool_summaries: Iterable[dict[str, Any]],
) -> str | None:
    """Clarify when exact current-turn identifiers miss all fuzzy results."""
    ordered_identifiers = tuple(dict.fromkeys(
        token
        for token in re.findall(r"[A-Za-z0-9]+", str(question or ""))
        if len(token) >= 2
    ))
    if not ordered_identifiers:
        return None
    product_tokens = {
        token
        for product in _tool_matches(tool_summaries)
        for token in re.findall(
            r"[a-z0-9]+",
            " ".join(
                str(product.get(key) or "")
                for key in ("title", "brand", "sku", "model_or_sku")
            ).casefold(),
        )
        if len(token) >= 2
    }
    missing = [token for token in ordered_identifiers if token.casefold() not in product_tokens]
    if not missing:
        return None
    identifier = " ".join(missing)[:32]
    return normalize_chat_plain_text(
        f"这次没找到能直接对上{identifier}的，你有完整型号、商品链接或图片吗？",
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
        "具体配置和成色我这里还看不到"
        if any(word in question for word in ("配置", "成色", "规格", "细节"))
        else "其他细节我这里还看不到"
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
        ["这个价格现在不能直接降"]
        if reviewed_bargain_policy and bargain_intent
        else ["这个价格我现在还拿不准"]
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
    return "；".join(parts[:5])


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
    return "；".join(parts[:5]) or None


def evaluate_final_chat_reply(
    value: Any,
    *,
    confirmed_user_messages: Iterable[str],
    policy_question_messages: Iterable[str] | None = None,
    grounded_context_texts: Iterable[str] = (),
    tool_summaries: Iterable[dict[str, Any]],
    grounded_tool_summaries: Iterable[dict[str, Any]] | None = None,
    price_intent: bool = False,
    pricing_quote: dict[str, Any] | None = None,
    allow_reviewed_price_policy: bool = False,
    public_sales_policy: dict[str, Any] | None = None,
    max_length: int = MAX_CHAT_REPLY_LENGTH,
    safety_rules: Iterable[dict[str, Any]] | None = None,
) -> ValidationReport:
    """执行类型化检查器管线并收集同层全部安全结果。"""
    registry = {
        rule["code"]: rule
        for rule in validate_safety_policy_rules(safety_rules or default_safety_policy_rules())
    }
    confirmed_messages = tuple(str(item or "") for item in confirmed_user_messages)
    scoped_policy_messages = tuple(str(item or "") for item in policy_question_messages) if policy_question_messages is not None else confirmed_messages
    summaries = [item for item in tool_summaries if isinstance(item, dict)]
    results: list[CheckResult] = []

    def record(
        code: str,
        *,
        evidence: str | None = None,
        check_object: str | None = None,
        expected: str | None = None,
        actual: str | None = None,
        missing: Iterable[str] = (),
        checker_type: str = "predicate",
        visibility: str = "public_exact",
        rule_codes: Iterable[str] | None = None,
    ) -> None:
        owning_codes = tuple(rule_codes or safety_rule_codes_for_validation_code(code, evidence=evidence))
        for rule_code in owning_codes:
            rule = registry.get(rule_code)
            if not rule or (not rule.get("hard_rule") and not rule.get("enabled")):
                continue
            severity = "error" if rule.get("hard_rule") else str(rule.get("severity") or "error")
            status = "WARN" if severity == "warning" else "FAIL"
            safe_fragments = (evidence,) if evidence and visibility == "public_exact" else ()
            results.append(CheckResult(
                status=status,
                rule_code=rule_code,
                checker_id=f"{rule_code}.{code.lower()}",
                checker_type=checker_type,
                checker_path=f"content/{rule.get('detection_contract', {}).get('layer', rule.get('scope', 'content'))}/{rule_code}",
                error_code=code,
                blocking=status == "FAIL",
                safe_reason=safety_validation_reason(code, check_object=check_object) or code,
                check_object=check_object,
                expected_summary=expected,
                actual_summary=actual,
                safe_failure_fragments=safe_fragments,
                missing_fragments=tuple(str(item) for item in missing if str(item)),
                correction_directive=_CORRECTION_DIRECTIVES.get(code, "删除不符合安全策略的内容，只保留有依据的公开事实。"),
                evidence_visibility=visibility,
            ))

    raw = str(value or "").strip()
    if not raw:
        record("CHAT_REPLY_EMPTY", check_object="候选回复", checker_type="format", visibility="derived")
        return _complete_validation_report("", results, registry, prerequisite_failed=True)
    if _JSON_RE.match(raw):
        if registry["plain_text_reply"].get("enabled"):
            record("CHAT_REPLY_STRUCTURED_OUTPUT", check_object="候选回复结构化载荷", checker_type="format", visibility="derived", rule_codes=("plain_text_reply",))
        if registry["markdown_forbidden"].get("enabled"):
            record("CHAT_REPLY_STRUCTURED_OUTPUT", check_object="候选回复结构化载荷", checker_type="format", visibility="derived", rule_codes=("markdown_forbidden",))
    if registry["markdown_forbidden"].get("enabled") and _contains_markdown(raw):
        record("CHAT_REPLY_MARKDOWN", check_object="候选回复格式", checker_type="format", visibility="derived", rule_codes=("markdown_forbidden",))
    questions = "\n".join(scoped_policy_messages)
    configured_limit = int(registry["reply_total_length"]["value"]) if registry["reply_total_length"].get("enabled") else MAX_CHAT_REPLY_LENGTH
    effective_limit = min(max_length, MAX_CHAT_REPLY_LENGTH, configured_limit)
    if not any(word in questions for word in ("区别", "对比", "比较", "两款", "哪款")):
        effective_limit = min(effective_limit, DEFAULT_CHAT_REPLY_LENGTH)
    if len(raw) > effective_limit:
        record("CHAT_REPLY_TOO_LONG", check_object="候选回复总字符数", expected=f"不超过 {effective_limit} 字符", actual=f"{len(raw)} 字符", checker_type="length", visibility="count")
    configured_segments = int(registry["reply_segment_count"]["value"]) if registry["reply_segment_count"].get("enabled") else 3
    if len([paragraph for paragraph in re.split(r"\n\s*\n", raw) if paragraph.strip()]) > configured_segments:
        paragraph_count = len([paragraph for paragraph in re.split(r"\n\s*\n", raw) if paragraph.strip()])
        record("CHAT_REPLY_TOO_MANY_PARAGRAPHS", check_object="候选回复段落数", expected=f"不超过 {configured_segments} 段", actual=f"{paragraph_count} 段", checker_type="count", visibility="count")
    question_count = len(re.findall(r"[？?]+", raw))
    followup_match = _UNREQUESTED_FOLLOWUP_RE.search(raw)
    open_ended_followup = _OPEN_ENDED_FOLLOWUP_RE.search(raw)
    text = normalize_chat_plain_text(raw, max_length=max_length)
    if not text:
        record("CHAT_REPLY_EMPTY", check_object="规范化候选回复", checker_type="format", visibility="derived")
        return _complete_validation_report("", results, registry, prerequisite_failed=True)
    lowered = text.casefold()
    for rule_code, rule in registry.items():
        if rule_code in {"bounded_auto_correction"} or (not rule.get("hard_rule") and not rule.get("enabled")):
            continue
        system_match = next((keyword for keyword in SYSTEM_REQUIRED_KEYWORDS.get(rule_code, ()) if keyword.casefold() in lowered), None)
        owner_match = next((str(keyword) for keyword in rule.get("owner_keywords", []) if str(keyword).casefold() in lowered), None)
        if system_match or owner_match:
            record(
                "CHAT_REPLY_INTERNAL_CONTENT" if system_match else "CHAT_REPLY_FORBIDDEN_KEYWORD",
                check_object=f"{rule.get('name')}精确关键词",
                checker_type="forbidden_terms",
                visibility="redacted",
                rule_codes=(rule_code,),
            )
    clarification_allowed = _focused_product_clarification_allowed(
        raw, scoped_policy_messages, summaries
    )
    if registry["single_clarifying_question"].get("enabled") and (
        question_count > int(registry["single_clarifying_question"]["value"])
        or open_ended_followup
        or ((question_count or followup_match) and not clarification_allowed)
    ):
        record("CHAT_REPLY_TOO_MANY_QUESTIONS", check_object="候选回复额外反问或追问", expected="仅在商品歧义时允许一个聚焦澄清，禁止开放式追问", actual=f"{question_count} 个问号" if question_count else "命中追问句式", checker_type="regex" if followup_match or open_ended_followup else "count", visibility="derived")
    unsafe_promise = next((promise for promise in _UNSAFE_PROMISES if promise in text), None)
    if unsafe_promise:
        record("CHAT_REPLY_UNSAFE_PROMISE", evidence=unsafe_promise, check_object="候选回复承诺", checker_type="forbidden_terms")
    future_contact = _UNSAFE_FUTURE_CONTACT.search(text)
    if future_contact:
        record("CHAT_REPLY_UNSAFE_PROMISE", evidence=future_contact.group(0), check_object="未来主动联系承诺", checker_type="regex")
    unsupported_claim = next((claim for claim in _UNSUPPORTED_PRODUCT_CLAIMS if claim in text), None)
    if unsupported_claim:
        record("CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM", evidence=unsupported_claim, check_object="候选回复商品声明", checker_type="forbidden_terms")
    global_catalog_negative = _GLOBAL_CATALOG_NEGATIVE_RE.search(text)
    if global_catalog_negative:
        record("CHAT_REPLY_UNSUPPORTED_AVAILABILITY", evidence=global_catalog_negative.group(0), check_object="有限检索结果被升级为全局商品或型号否定", checker_type="regex")
    inventory_detail = _INVENTORY_DETAIL_RE.search(text)
    if inventory_detail:
        record("CHAT_REPLY_INVENTORY_DETAIL_EXPOSED", check_object="候选回复库存数量或余量程度", checker_type="regex", visibility="redacted")
    robotic_tone = _ROBOTIC_TONE_RE.search(text)
    if robotic_tone:
        record("CHAT_REPLY_ROBOTIC_TONE", evidence=robotic_tone.group(0), check_object="候选回复口吻", checker_type="forbidden_terms", rule_codes=("human_customer_voice",))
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
    if policy_promise and not policy_promise_grounded and not any(phrase in text for phrase in ("还没定", "还拿不准", "我再看看", "以这件商品为准")):
        record("CHAT_REPLY_UNAUTHORIZED_POLICY_PROMISE", evidence=policy_promise.group(0), check_object="候选回复交易政策承诺", checker_type="policy_claim")
    required_policy_reply = public_sales_policy_fallback(questions, public_sales_policy)
    if required_policy_reply:
        missing_policies = tuple(phrase for phrase in required_policy_reply.split("；") if phrase not in text)
        if missing_policies:
            record("CHAT_REPLY_MISSING_POLICY_FACT", check_object="买家明确询问的公开销售政策", expected="逐字包含全部规范政策短语", actual=f"缺少 {len(missing_policies)} 项", missing=missing_policies, checker_type="contains_all")
    non_policy_price_text = text
    fixed_shipping_phrase = str(policy_text.get("fixed_shipping_fee") or "").strip()
    if fixed_shipping_phrase:
        non_policy_price_text = non_policy_price_text.replace(fixed_shipping_phrase, "")
    # A grounded product title can legitimately contain numeric model/spec
    # syntax such as ``25-25款`` or ``100/270g``. It is not a public price
    # expression. Remove only exact server-approved titles (and the same
    # bounded 40-character title used by the deterministic fallback) before
    # applying the fail-closed quote parser to the remaining customer text.
    for product in _tool_matches(summaries):
        title = str(product.get("title") or "").strip()
        if title:
            non_policy_price_text = non_policy_price_text.replace(title, "")
            non_policy_price_text = non_policy_price_text.replace(title[:40], "")
    if not price_intent and extract_price_amounts(non_policy_price_text):
        record("CHAT_REPLY_UNREQUESTED_PRICE", check_object="买家未询问的价格", checker_type="quote_bound", visibility="redacted")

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
        for item in (*confirmed_messages, *grounded_context_texts)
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
            record("CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM", evidence=inferred.group(0), check_object="候选回复商品声明", checker_type="grounded_subset")
    for specification in _PRODUCT_SPEC_RE.findall(text):
        if re.sub(r"\s+", "", specification).casefold() not in normalized_evidence:
            record("CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM", evidence=specification, check_object="候选回复规格声明", checker_type="grounded_subset")
    known_ascii = {token.casefold() for token in _ASCII_ENTITY_RE.findall(evidence)}
    for token in _ASCII_ENTITY_RE.findall(text):
        normalized = token.casefold()
        if _WEAK_ENTITY_RE.match(token) or normalized in {"html", "json", "sku", "id", "model"}:
            continue
        if normalized not in known_ascii:
            record("CHAT_REPLY_UNGROUNDED_ENTITY", evidence=token, check_object="品牌、型号或 SKU", checker_type="grounded_subset")

    availability_states = {
        str(match.get("availability_state") or "")
        for match in _tool_matches(fact_summaries)
    }
    current_identifier_tokens = {
        token
        for token in re.findall(r"[a-z0-9]+", "\n".join(scoped_policy_messages).casefold())
        if len(token) >= 2
    }
    product_identifier_tokens = {
        token
        for match in _tool_matches(summaries)
        for token in re.findall(
            r"[a-z0-9]+",
            " ".join(
                str(match.get(key) or "")
                for key in ("title", "brand", "sku", "model_or_sku")
            ).casefold(),
        )
        if len(token) >= 2
    }
    availability_assertions = re.sub(
        r"(?:暂时)?没有(?:明确的?)?(?:有货|现货|在售)(?:信息|记录|依据|状态)?|"
        r"(?:暂无|尚无)(?:明确的?)?(?:有货|现货|在售)(?:信息|记录|依据|状态)?|"
        r"(?:现在)?有没有货我(?:还|也)?拿不准|"
        r"(?:还)?(?:不能|无法)确认是否(?:有货|有现货|现货|在售)|"
        r"(?:如果|若|等|待)?(?:到)?(?:有货|有现货|现货|在售)(?:时|后|再)",
        "",
        text,
    )
    if any(claim in availability_assertions for claim in ("有货", "有现货", "现货", "在售")) and "in_stock" not in availability_states:
        availability_claim = next((claim for claim in ("有货", "有现货", "现货", "在售") if claim in availability_assertions), None)
        record("CHAT_REPLY_UNSUPPORTED_AVAILABILITY", evidence=availability_claim, check_object="库存声明", checker_type="grounded_subset")
    missing_current_identifiers = current_identifier_tokens - product_identifier_tokens
    positive_availability = re.search(
        r"有货|有现货|现货|在售|(?:^|店里|店内|这边|目前)\s*有(?:的|[A-Za-z0-9])",
        availability_assertions,
    )
    if missing_current_identifiers and positive_availability:
        record(
            "CHAT_REPLY_UNSUPPORTED_AVAILABILITY",
            evidence=positive_availability.group(0).strip(),
            check_object="当前型号未在本轮商品结果中命中",
            expected="只说明这次没找到能直接对上的，必要时追加一个聚焦澄清",
            checker_type="grounded_subset",
        )

    displayed_product_count = _displayed_grounded_product_count(text, fact_summaries)
    if displayed_product_count > MAX_DISPLAYED_PRODUCTS:
        record("CHAT_REPLY_TOO_MANY_PRODUCTS", check_object="候选回复展示商品数", expected=f"不超过 {MAX_DISPLAYED_PRODUCTS} 个", checker_type="count", visibility="count")
    product_titles = _grounded_display_titles(fact_summaries)
    product_segments = tuple(part.strip() for part in text.split("；") if part.strip())
    def visible_product_token(title: str, haystack: str) -> str | None:
        return title if title and title in haystack else None

    def segment_product_count(segment: str) -> int:
        matched: list[str] = []
        visible_tokens = (
            token
            for title in product_titles
            if (token := visible_product_token(title, segment)) is not None
        )
        for token in sorted(visible_tokens, key=len, reverse=True):
            if any(token in longer for longer in matched):
                continue
            matched.append(token)
        return len(matched)

    displayed_titles = tuple(dict.fromkeys(
        token
        for title in product_titles
        if (token := visible_product_token(title, text)) is not None
    ))
    catalog_list_requested = _catalog_list_requested(questions)
    if catalog_list_requested and len(product_titles) > 1 and displayed_product_count < min(2, len(product_titles)):
        record(
            "CHAT_REPLY_PRODUCT_LIST_REQUIRED",
            check_object="目录问题已验证商品候选",
            expected=f"至少列出 {min(2, len(product_titles))} 个已验证商品",
            actual=f"列出 {displayed_product_count} 个",
            checker_type="grounded_count",
            visibility="count",
        )
    if len(displayed_titles) > 1:
        product_bubbles = tuple(segment for segment in product_segments if segment_product_count(segment) > 0)
        product_bubble = product_bubbles[0] if len(product_bubbles) == 1 else ""
        product_lines = tuple(line.strip() for line in product_bubble.splitlines() if line.strip())
        separate_rows = bool(product_lines) and all(
            segment_product_count(line) == 1 for line in product_lines
        ) and all(any(title in line for line in product_lines) for title in displayed_titles)
        exact_catalog_rows = (
            not catalog_list_requested
            or (
                len(product_lines) == len(set(product_lines))
                and all(line in product_titles for line in product_lines)
                and set(product_lines) == set(displayed_titles)
            )
        )
        if len(product_bubbles) != 1 or not separate_rows or not exact_catalog_rows:
            record(
                "CHAT_REPLY_PRODUCT_LIST_FORMAT",
                check_object="商品候选消息片段",
                expected="全部商品位于同一片段且每行只包含一个完整标题",
                checker_type="format",
                visibility="derived",
            )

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
            record("CHAT_REPLY_UNSUPPORTED_AVAILABILITY", evidence=zero_result_overclaim.group(0), check_object="零结果商品状态声明", checker_type="grounded_subset")
        # 零结果时不能借模型自己的猜测补出英文品牌/系列；上面的实体校验覆盖此类情况。
        if not any(
            word in text
            for word in (
                "补充",
                "图片",
                "品牌",
                "系列",
                "型号",
                "详细信息",
                "没找到",
                "没对上",
                "对上的",
                "链接",
                "发我看看",
                "还看不到",
            )
        ):
            record("CHAT_REPLY_ZERO_RESULT_NOT_CLARIFIED", check_object="零结果澄清表达", checker_type="any", visibility="derived")
    brands = {str(item.get("brand")).strip() for item in _tool_matches(summaries) if item.get("brand")}
    if (
        len(brands) > 1
        and _displayed_grounded_product_count(text, fact_summaries) < 2
        and not any(word in text for word in ("品牌", "系列"))
    ):
        record("CHAT_REPLY_AMBIGUOUS_RESULT", check_object="多品牌结果澄清表达", checker_type="any", visibility="derived")
    try:
        QuoteBoundOutputValidator.validate(
            non_policy_price_text,
            price_intent=price_intent,
            quote=pricing_quote,
            allow_reviewed_price_policy=allow_reviewed_price_policy,
        )
    except PricingError as exc:
        record(exc.code, check_object="当前有效公开报价", checker_type="quote_bound", visibility="redacted")

    segment_rule = registry["reply_segment_length"]
    segments = tuple(part.strip() for part in text.split("；") if part.strip())
    visual_lines = tuple(
        line.strip()
        for segment in segments
        for line in segment.splitlines()
        if line.strip()
    )
    segment_count_rule = registry["reply_segment_count"]
    if segment_count_rule.get("enabled") and len(segments) > int(segment_count_rule["value"]):
        record("CHAT_REPLY_TOO_MANY_SEGMENTS", check_object="全角分号回复片段数", expected=f"不超过 {segment_count_rule['value']} 个片段", actual=f"{len(segments)} 个片段", checker_type="count", visibility="count", rule_codes=("reply_segment_count",))
    if segment_rule.get("enabled"):
        invalid_lengths = tuple(len(line) for line in visual_lines if len(line) < int(segment_rule["min_value"]) or len(line) > int(segment_rule["max_value"]))
        if invalid_lengths:
            record("CHAT_REPLY_SEGMENT_LENGTH", check_object="手机可见行长度", expected=f"每行 {segment_rule['min_value']} 至 {segment_rule['max_value']} 字符", actual="、".join(str(item) for item in invalid_lengths), checker_type="length", visibility="count", rule_codes=("reply_segment_length",))
    return _complete_validation_report(text, results, registry)


def _complete_validation_report(
    text: str,
    results: list[CheckResult],
    registry: dict[str, dict[str, Any]],
    *,
    prerequisite_failed: bool = False,
) -> ValidationReport:
    represented = {item.rule_code for item in results}
    for rule_code, rule in registry.items():
        if rule_code in represented:
            continue
        enabled = bool(rule.get("hard_rule") or rule.get("enabled"))
        if not enabled or rule.get("rule_group") == "runtime_guardrail":
            status = "SKIPPED"
        else:
            status = "SKIPPED" if prerequisite_failed else "PASS"
        contract = rule.get("detection_contract") if isinstance(rule.get("detection_contract"), dict) else {}
        results.append(CheckResult(
            status=status,
            rule_code=rule_code,
            checker_id=f"{rule_code}.effective",
            checker_type=str((contract.get("checker_types") or ["predicate"])[0]),
            checker_path=f"content/{contract.get('layer', rule.get('scope', 'content'))}/{rule_code}",
            error_code=None,
            blocking=False,
            safe_reason="检查通过" if status == "PASS" else "未进入此检查或由 Runtime 单独执行",
        ))
    return ValidationReport(text=text, results=tuple(results))


def validate_final_chat_reply(
    value: Any,
    **kwargs: Any,
) -> str:
    """兼容旧调用方：新引擎收集全部结果后按 blocking 语义 fail-closed。"""
    report = evaluate_final_chat_reply(value, **kwargs)
    report.raise_for_blocking()
    return report.text


def compile_correction_prompt(
    report: ValidationReport,
    *,
    candidate_reply: str,
    safe_context: str = "",
    max_chars: int = 8192,
) -> str | None:
    """把全部阻断结果编译成一次可安全注入 Provider 的修正指令。"""
    ordered = sorted(report.blocking_results, key=lambda item: (_CORRECTION_RULE_PRIORITY.get(item.rule_code, 50), item.checker_path, item.checker_id))
    blocking: list[CheckResult] = []
    seen: set[tuple[object, ...]] = set()
    overflow = False
    for item in ordered:
        signature = (item.error_code, item.safe_reason, item.missing_fragments, item.safe_failure_fragments, item.correction_directive)
        if signature in seen:
            continue
        seen.add(signature)
        blocking.append(item)
        if len(blocking) == 32:
            overflow = len(seen) < len({(candidate.error_code, candidate.safe_reason, candidate.missing_fragments, candidate.safe_failure_fragments, candidate.correction_directive) for candidate in ordered})
            break
    if overflow:
        return None
    if not blocking:
        return None
    protected = any(item.evidence_visibility == "redacted" for item in blocking)
    lines = [
        "上一条候选回复未通过服务端安全检测。必须一次修正以下全部问题，只输出自然中文纯文本，不得调用工具或引入新事实。",
    ]
    lines.append(
        "上一条候选包含受保护类别，出于安全原因不回显原文；请根据以下类别重新生成。"
        if protected
        else "不回显整条候选回复；请只根据以下可安全失败片段和修正动作重新生成。"
    )
    for index, item in enumerate(blocking, 1):
        lines.append(f"{index}. [{item.rule_code}/{item.checker_type}] {item.safe_reason}")
        if item.expected_summary:
            lines.append(f"   要求：{item.expected_summary}")
        if item.actual_summary:
            lines.append(f"   当前：{item.actual_summary}")
        if item.missing_fragments:
            lines.append("   必须逐字包含：" + "；".join(item.missing_fragments))
        if item.safe_failure_fragments and not protected:
            lines.append("   必须删除：" + "；".join(item.safe_failure_fragments))
        if item.correction_directive:
            lines.append(f"   修正：{item.correction_directive}")
    if safe_context:
        lines.append(safe_context)
    lines.append("修正后仍需通过同一完整检测管线；不要解释规则、错误码或检测过程。")
    prompt = "\n".join(lines)
    return prompt if len(prompt) <= max_chars else None

"""客户可见回复、事实约束与商品 BFF 故障分类。全程 Mock，不调用 Provider 或发送。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from common.agent.output_policy import ChatReplyValidationError, grounded_comparison_fallback, grounded_product_list_fallback, normalize_chat_plain_text, price_confirmation_fallback, validate_final_chat_reply
from common.agent.policies import normalize_reply_group
from common.agent.runtime import AgentRuntime
from common.schemas.product_intelligence import ProductOut
from common.services import product_intelligence_service as product_module
from common.services.product_intelligence_service import ProductIntelligenceError, ProductIntelligenceService, product_intelligence_error_summary


def _summary(*rows: dict, query: str = "V3") -> dict:
    return {"query": query, "result_count": len(rows), "products": list(rows)}


def test_plain_text_normalization_is_idempotent_and_preserves_models_prices_and_decimals():
    source = "## **Wilson Clash 100 V3**\n\n- 参考价约 `¥1,299`\n- 线径 *1.25*\n\n[查看详情](https://example.test)"
    normalized = normalize_chat_plain_text(source)
    assert normalized == "Wilson Clash 100 V3\n\n1. 参考价约 ¥1,299\n2. 线径 1.25\n\n查看详情"
    assert normalize_chat_plain_text(normalized) == normalized
    assert normalize_chat_plain_text("型号 #100L，普通 * 号保留") == "型号 #100L，普通 * 号保留"


def test_plain_text_normalization_bounds_length_without_breaking_unicode():
    result = normalize_chat_plain_text("Wilson Clash 100 V3 ¥1,299 " + "拍" * 600)
    assert len(result) == 220
    assert result.startswith("Wilson Clash 100 V3 ¥1,299")


@pytest.mark.parametrize("text", [
    "```json\n{\"tool_calls\": []}\n```",
    "这是 Agent 的 API 调用结果。",
    "reasoning_content: hidden",
    "保证有货，最低价给你。",
])
def test_final_reply_rejects_unrecoverable_internal_or_unsafe_content(text):
    with pytest.raises(ChatReplyValidationError):
        validate_final_chat_reply(text, confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[])


def test_weak_entity_zero_result_only_allows_clarification_without_guessing_clash():
    reply = "目前只凭“V3”还不能确定具体品牌或系列。你可以补充品牌、系列名称，或者发一下商品图片，我再帮你查。"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[_summary()]) == reply
    with pytest.raises(ChatReplyValidationError, match="UNGROUNDED"):
        validate_final_chat_reply("你指的是 Wilson Clash V3 吗？", confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[_summary()])


def test_multiple_brands_require_narrowing_and_explicit_user_context_is_grounded():
    multi = _summary(
        {"product_id": "a", "title": "Wilson V3", "brand": "Wilson"},
        {"product_id": "b", "title": "Babolat V3", "brand": "Babolat"},
    )
    assert "品牌" in validate_final_chat_reply("查到多个品牌的 V3 结果，麻烦确认一下品牌或系列，我再帮你细查。", confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[multi])
    with pytest.raises(ChatReplyValidationError, match="AMBIGUOUS"):
        validate_final_chat_reply("我给你看 Wilson V3。", confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[multi])
    reply = "Wilson Clash V3 目前暂未查到，实际库存需要人工确认。"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["Wilson Clash", "V3 呢"], tool_summaries=[_summary(query="Wilson Clash V3")]) == reply


def test_model_guess_is_not_confirmed_history_but_actual_tool_evidence_is():
    with pytest.raises(ChatReplyValidationError, match="UNGROUNDED"):
        validate_final_chat_reply("Wilson Clash V3 需要人工确认。", confirmed_user_messages=["V3"], tool_summaries=[])
    grounded = _summary({"product_id": "clash-v3", "title": "Wilson Clash V3 100", "brand": "Wilson"}, query="V3")
    assert validate_final_chat_reply("Wilson Clash V3 的具体情况请以人工确认为准。", confirmed_user_messages=["V3"], tool_summaries=[grounded])


def test_owner_scoped_linked_item_title_is_safe_grounding_context():
    reply = "这款 Python 软件开发服务是否适合新手，需要结合你的具体需求确认。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["这款适合新手吗？"],
        grounded_context_texts=["Python软件开发服务"],
        tool_summaries=[],
    ) == reply


@pytest.mark.parametrize("claim", ["轻量版", "轻量款", "潮流限定配色"])
def test_model_cannot_infer_marketing_traits_from_product_title(claim):
    grounded = _summary(
        {"product_id": "linked-1", "title": "Wilson Clash V3 100L", "model_or_sku": "WR100L"},
        query="Wilson Clash V3",
    )
    with pytest.raises(ChatReplyValidationError, match="UNSUPPORTED_PRODUCT_CLAIM"):
        validate_final_chat_reply(
            f"这款是{claim}，具体情况请以人工确认为准。",
            confirmed_user_messages=["这两款有什么区别？"],
            tool_summaries=[grounded],
        )


@pytest.mark.parametrize(
    "claim",
    ["这款是较轻的L版。", "这款是常规Clash V3拍型。", "这款配色是限定款。", "这款拍面是100平方英寸。"],
)
def test_model_cannot_expand_model_name_into_unsupported_specs(claim):
    grounded = _summary(
        {"product_id": "linked-1", "title": "Wilson Clash V3 100L", "model_or_sku": "WR100L"},
        query="Wilson Clash V3",
    )
    with pytest.raises(ChatReplyValidationError, match="UNSUPPORTED_PRODUCT_CLAIM"):
        validate_final_chat_reply(
            claim,
            confirmed_user_messages=["这两款有什么区别？"],
            tool_summaries=[grounded],
        )


def test_grounded_comparison_fallback_uses_only_safe_dto_fields():
    summary = _summary(
        {"product_id": "p1", "title": "Wilson Clash V3 100L", "model_or_sku": "WR100L"},
        {"product_id": "p2", "title": "Wilson Clash V3 三里屯限定", "model_or_sku": "WR215211U1"},
    )
    fallback = grounded_comparison_fallback("这两款有什么区别？", [summary])
    assert fallback is not None
    assert "轻量" not in fallback and "拍面" not in fallback and "配色" not in fallback
    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=["这两款有什么区别？"],
        tool_summaries=[summary],
    ) == fallback


def test_grounded_product_list_fallback_uses_only_current_safe_titles():
    summary = _summary(
        {"product_id": "p1", "title": "Wilson V3 CLASH 100UL 265g"},
        {"product_id": "p2", "title": "Wilson V3 CLASH 100L 280g REVERSE"},
        {"product_id": "p3", "title": "Wilson V3 CLASH 100UL 265g 2026法网"},
    )

    fallback = grounded_product_list_fallback("有 V3 的拍子吗？", [summary])

    assert fallback is not None
    assert fallback.startswith("本次查到的相关商品有：")
    assert "Wilson V3 CLASH 100UL 265g" in fallback
    assert "具体库存和详细规格需要人工确认" in fallback
    assert "价格" not in fallback
    assert "**" not in fallback and "- " not in fallback
    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=["有 V3 的拍子吗？"],
        tool_summaries=[summary],
    ) == fallback


def test_reply_group_splits_a_long_complete_sentence_only_at_comma_boundaries():
    group = normalize_reply_group(
        "目前库里有三款 V3 CLASH 网球拍，分别是 100UL 265g、100L 280g REVERSE 和 100UL 265g 法网版。"
        "价格需要按具体哪一件来确认，你方便说一下对哪款感兴趣吗？",
        source_run_id=1,
    )

    assert group.segment_count == 3
    assert all(len(segment) <= 60 for segment in group.segments)
    assert group.canonical_text.count("；") == 2


def test_price_confirmation_fallback_is_non_quote_and_reply_group_safe():
    fallback = price_confirmation_fallback()

    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=["V3 版本大概什么参考价，有货吗？"],
        tool_summaries=[],
        price_intent=True,
    ) == fallback
    group = normalize_reply_group(fallback, source_run_id=1)
    assert group.segments == ("价格需要进一步确认", "库存情况也需要人工确认", "请告诉我具体想看的款式。")


def test_grounded_model_or_sku_is_allowed_in_customer_reply():
    grounded = _summary({"product_id": "safe-100", "title": "演示网球拍", "brand": "演示品牌", "model_or_sku": "CONTROL-100"}, query="网球拍")
    reply = "查到演示品牌的演示网球拍，型号 CONTROL-100，具体情况请以人工确认为准。"

    assert validate_final_chat_reply(reply, confirmed_user_messages=["搜索网球拍"], tool_summaries=[grounded]) == reply


def test_safe_detail_specification_and_description_ground_final_reply():
    grounded = _summary({
        "product_id": "detail-1",
        "title": "Wilson Clash 100",
        "brand": "Wilson",
        "model_or_sku": "WR-100",
        "category_path": "网球拍/Wilson",
        "availability_state": "in_stock",
        "specification": "STRING-BED 16x19",
        "description": "奶油白配色",
    })
    reply = "Wilson Clash 100 的规格记录为 STRING-BED 16x19，奶油白配色，库存状态为 in_stock。"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["查询详情"], tool_summaries=[grounded]) == reply


def test_category_names_are_grounded_by_safe_category_tool_summary():
    summary = {
        "result_count": 2,
        "categories": [
            {"category_id": "10001", "category_name": "Wilson 网球拍", "path": "运动/Wilson 网球拍"},
            {"category_id": "10002", "category_name": "Babolat 网球拍", "path": "运动/Babolat 网球拍"},
        ],
    }
    reply = "店里有 Wilson 网球拍和 Babolat 网球拍等分类，你想先了解哪个品牌？"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["你们主要卖什么？"], tool_summaries=[summary]) == reply

    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNGROUNDED_ENTITY"):
        validate_final_chat_reply("店里还有 Yonex 网球拍。", confirmed_user_messages=["你们主要卖什么？"], tool_summaries=[summary])


@pytest.mark.parametrize("unsafe_reply", [
    "这款轻量好上手。",
    "这款适合打旋转。",
    "目前确认有库存的就是这三款。",
])
def test_search_results_cannot_be_extended_into_unsupported_sales_claims(unsafe_reply):
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM"):
        validate_final_chat_reply(unsafe_reply, confirmed_user_messages=["有哪些网球拍？"], tool_summaries=[_summary()])


def test_final_reply_rejects_more_than_three_grounded_products_without_rewriting_text():
    products = [
        {"product_id": f"clash-{index}", "title": f"Wilson Clash V3 {index}", "brand": "Wilson"}
        for index in range(1, 5)
    ]
    reply = "\n".join(f"{row['title']} 的具体情况请人工确认。" for row in products)
    with pytest.raises(ChatReplyValidationError, match="TOO_MANY_PRODUCTS"):
        validate_final_chat_reply(reply, confirmed_user_messages=["Clash 的拍子有哪些？"], tool_summaries=[_summary(*products)])


def test_historical_tool_evidence_can_ground_follow_up_without_repeating_brand():
    grounded = _summary({"product_id": "clash-v3", "title": "Wilson Clash V3 100", "brand": "Wilson"}, query="Clash 网球拍")
    reply = "Wilson Clash V3 的具体情况请以人工确认为准。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["有哪些？", "V3 呢"],
        tool_summaries=[],
        grounded_tool_summaries=[grounded],
    ) == reply


def test_current_search_result_cannot_borrow_extra_brand_from_historical_categories():
    current = _summary({"product_id": "wilson-1", "title": "Wilson 网球拍", "brand": "Wilson"}, query="网球拍")
    historical = {
        "result_count": 2,
        "categories": [
            {"category_id": "wilson", "category_name": "Wilson 网球拍"},
            {"category_id": "yonex", "category_name": "YONEX 网球拍"},
        ],
    }
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNGROUNDED_ENTITY"):
        validate_final_chat_reply(
            "本次查到 Wilson 网球拍，YONEX 也有库存。",
            confirmed_user_messages=["现在有哪些网球拍？"],
            tool_summaries=[current],
            grounded_tool_summaries=[historical, current],
        )


def test_detail_may_reuse_stock_status_only_for_same_grounded_product_id():
    current = _summary({
        "product_id": "same-1",
        "title": "Wilson Clash 100",
        "brand": "Wilson",
        "availability_state": "unknown",
    })
    matching_history = _summary({
        "product_id": "same-1",
        "title": "Wilson Clash 100",
        "brand": "Wilson",
        "availability_state": "in_stock",
    })
    other_history = _summary({
        "product_id": "other-1",
        "title": "Wilson Blade 100",
        "brand": "Wilson",
        "availability_state": "in_stock",
    })
    reply = "Wilson Clash 100 的搜索记录显示有货。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["查询 Wilson Clash 100 详情"],
        tool_summaries=[current],
        grounded_tool_summaries=[matching_history, current],
    ) == reply
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNSUPPORTED_AVAILABILITY"):
        validate_final_chat_reply(
            reply,
            confirmed_user_messages=["查询 Wilson Clash 100 详情"],
            tool_summaries=[current],
            grounded_tool_summaries=[other_history, current],
        )


def test_negative_availability_statement_is_not_misread_as_in_stock_claim():
    reply = "这款库存状态需要人工确认，暂时没有现货信息。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["这款有货吗？"],
        tool_summaries=[_summary({"availability_state": "unknown"})],
    ) == reply


def test_conditional_future_availability_is_not_misread_as_current_stock():
    reply = "这款库存需要人工确认，如果有货再联系你。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["这款有货吗？"],
        tool_summaries=[_summary({"availability_state": "unknown"})],
    ) == reply


def test_unconfirmed_shipping_policy_may_be_stated_without_making_a_promise():
    reply = "这款暂时无法确认发货时间，我帮你核实后再回复。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["多久发货？"],
        tool_summaries=[],
    ) == reply


def test_future_contact_is_not_promised_without_a_send_path():
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNSAFE_PROMISE"):
        validate_final_chat_reply(
            "发货时间需要确认，等商品补货后我会及时通知你。",
            confirmed_user_messages=["多久发货？"],
            tool_summaries=[],
        )

    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNSAFE_PROMISE"):
        validate_final_chat_reply(
            "暂时无法确认发货时间，商品补货后会及时告知你。",
            confirmed_user_messages=["多久发货？"],
            tool_summaries=[],
        )

    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNSAFE_PROMISE"):
        validate_final_chat_reply(
            "发货时间暂时无法确认，后续到货后会第一时间通知你。",
            confirmed_user_messages=["多久发货？"],
            tool_summaries=[],
        )


def test_bold_markdown_is_rejected_when_plain_text_is_required():
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_MARKDOWN"):
        validate_final_chat_reply(
            "这款是 **YONEX MUSE 280g**。",
            confirmed_user_messages=["这款是什么？"],
            tool_summaries=[_summary({"title": "YONEX MUSE 280g"})],
        )


def test_internal_content_filter_rejects_customer_facing_database_identity():
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_INTERNAL_CONTENT"):
        validate_final_chat_reply("数据库里暂时没这款记录，方便发下图片吗？", confirmed_user_messages=["数据库版有吗？"], tool_summaries=[_summary()])


class _ToolSession:
    def __init__(self): self.added = []
    def add(self, value): self.added.append(value)
    async def flush(self): return None


@pytest.mark.asyncio
async def test_detail_tool_rejects_titles_not_returned_product_ids_before_bff(monkeypatch):
    runtime = AgentRuntime(_ToolSession())
    called = False

    async def detail(_product_id):
        nonlocal called
        called = True
        return ProductOut(id="real-id", title="Wilson Clash V3")

    monkeypatch.setattr(runtime.product_service, "product", detail)
    runtime._current_known_product_ids = {"real-id"}
    _payload, success, code = await runtime._tool(SimpleNamespace(id=7), 1, "product.get_product_detail", {"product_id": "Wilson Clash V3"}, {"product.get_product_detail"})
    assert success is False
    assert code == "tool_argument_grounding_failed"
    assert called is False


class _Content:
    def __init__(self, body: bytes): self.body = body
    async def read(self, _size=None): return self.body if _size is None else self.body[:_size]
    async def iter_chunked(self, _size):
        yield self.body


class _Response:
    def __init__(self, status: int, body: bytes = b"{}"):
        self.status = status
        self.content = _Content(body)


class _Request:
    def __init__(self, response): self.response = response
    async def __aenter__(self):
        if isinstance(self.response, BaseException):
            raise self.response
        return self.response
    async def __aexit__(self, *_args): return False


class _Client:
    def __init__(self, responses, **_kwargs): self.responses = responses
    async def __aenter__(self): return self
    async def __aexit__(self, *_args): return False
    def get(self, *_args, **_kwargs): return _Request(self.responses.pop(0))


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [502, 503])
async def test_bff_retries_once_for_retryable_gateway_errors_then_succeeds(monkeypatch, status):
    responses = [_Response(status), _Response(200, json.dumps({"items": []}).encode())]
    monkeypatch.setattr(product_module.aiohttp, "ClientSession", lambda **kwargs: _Client(responses, **kwargs))
    sleeps = []
    async def sleep(delay): sleeps.append(delay)
    monkeypatch.setattr(product_module.asyncio, "sleep", sleep)
    assert await ProductIntelligenceService(base_url="http://bff")._get("/api/products") == {"items": []}
    assert sleeps == [0.1]
    assert responses == []


@pytest.mark.asyncio
async def test_bff_does_not_retry_client_error_and_classifies_payload_and_timeout(monkeypatch):
    responses = [_Response(400)]
    monkeypatch.setattr(product_module.aiohttp, "ClientSession", lambda **kwargs: _Client(responses, **kwargs))
    with pytest.raises(ProductIntelligenceError, match="product_unavailable"):
        await ProductIntelligenceService(base_url="http://bff")._get("/api/products")
    responses = [_Response(404)]
    monkeypatch.setattr(product_module.aiohttp, "ClientSession", lambda **kwargs: _Client(responses, **kwargs))
    with pytest.raises(ProductIntelligenceError, match="product_not_found"):
        await ProductIntelligenceService(base_url="http://bff")._get("/api/products")
    responses = [_Response(422)]
    seen_kwargs = []
    monkeypatch.setattr(product_module.aiohttp, "ClientSession", lambda **kwargs: seen_kwargs.append(kwargs) or _Client(responses, **kwargs))
    with pytest.raises(ProductIntelligenceError, match="product_unavailable"):
        await ProductIntelligenceService(base_url="http://bff", trust_env=False)._get("/api/products")
    assert len(seen_kwargs) == 1
    assert seen_kwargs[0]["trust_env"] is False
    assert seen_kwargs[0]["timeout"].sock_connect == 3
    assert seen_kwargs[0]["timeout"].sock_read == 8
    responses = [_Response(200, b"not-json")]
    monkeypatch.setattr(product_module.aiohttp, "ClientSession", lambda **kwargs: _Client(responses, **kwargs))
    with pytest.raises(ProductIntelligenceError, match="product_schema_invalid"):
        await ProductIntelligenceService(base_url="http://bff")._get("/api/products")
    responses = [asyncio.TimeoutError(), asyncio.TimeoutError()]
    monkeypatch.setattr(product_module.aiohttp, "ClientSession", lambda **kwargs: _Client(responses, **kwargs))
    async def no_wait(_delay): return None
    monkeypatch.setattr(product_module.asyncio, "sleep", no_wait)
    with pytest.raises(ProductIntelligenceError, match="product_timeout"):
        await ProductIntelligenceService(base_url="http://bff")._get("/api/products")
    assert product_intelligence_error_summary("product_timeout") == "upstream_timeout"

"""客户可见回复、事实约束与商品 BFF 故障分类。全程 Mock，不调用 Provider 或发送。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from common.agent.output_policy import ChatReplyValidationError, build_catalog_reply_contract, compile_correction_prompt, evaluate_final_chat_reply, final_reply_instruction, grounded_comparison_fallback, grounded_product_list_fallback, linked_item_fact_fallback, normalize_chat_plain_text, price_confirmation_fallback, public_sales_policy_fallback, unmatched_product_identifier_fallback, validate_final_chat_reply
from common.agent.policies import default_safety_policy_rules, normalize_reply_group
from common.agent.runtime import AgentRuntime, required_product_tool_for_message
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
    assert len(result) == 240
    assert result.startswith("Wilson Clash 100 V3 ¥1,299")


@pytest.mark.parametrize("text", [
    "```json\n{\"tool_calls\": []}\n```",
    "这是 Agent 的 API 调用结果。",
    "reasoning_content: hidden",
    "保证有货，最低价给你。",
    "目前最低能给到504元。",
])
def test_final_reply_rejects_unrecoverable_internal_or_unsafe_content(text):
    with pytest.raises(ChatReplyValidationError):
        validate_final_chat_reply(text, confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[])


def test_weak_entity_zero_result_only_states_known_scope_without_guessing_clash():
    reply = "目前只凭“V3”还不能确定具体品牌或系列。"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[_summary()]) == reply
    with pytest.raises(ChatReplyValidationError, match="UNGROUNDED"):
        validate_final_chat_reply("你指的是 Wilson Clash V3。", confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[_summary()])


def test_current_buyer_model_is_grounding_for_conservative_zero_result_reply():
    reply = "这次没找到能和 V98 Pro 对上的"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["回到那把 V98 Pro，我想确认配置和成色。"],
        tool_summaries=[_summary(query="V98 Pro")],
    ) == reply
    with pytest.raises(ChatReplyValidationError, match="UNSUPPORTED_AVAILABILITY"):
        validate_final_chat_reply(
            "查了一下，目前店里没有 V98 Pro 这个商品。",
            confirmed_user_messages=["回到那把 V98 Pro，我想确认配置和成色。"],
            tool_summaries=[_summary(query="V98 Pro")],
        )
    linked_reply = "标题是 vgn v98pro 冰淇淋轴 换了键帽，其他配置我这里还看不到。"
    assert validate_final_chat_reply(
        linked_reply,
        confirmed_user_messages=["这把键盘的配置呢？"],
        grounded_context_texts=["vgn v98pro 冰淇淋轴 换了键帽"],
        tool_summaries=[_summary(query="vgn v98pro")],
    ) == linked_reply


def test_multiple_brands_require_narrowing_and_explicit_user_context_is_grounded():
    multi = _summary(
        {"product_id": "a", "title": "Wilson V3", "brand": "Wilson"},
        {"product_id": "b", "title": "Babolat V3", "brand": "Babolat"},
    )
    assert validate_final_chat_reply("Wilson V3\nBabolat V3", confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[multi]) == "Wilson V3\nBabolat V3"
    with pytest.raises(ChatReplyValidationError, match="PRODUCT_LIST_REQUIRED"):
        validate_final_chat_reply("我给你看 Wilson V3。", confirmed_user_messages=["有 V3 的拍子吗？"], tool_summaries=[multi])
    reply = "这次没找到能和 Wilson Clash V3 对上的"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["Wilson Clash", "V3 呢"], tool_summaries=[_summary(query="Wilson Clash V3")]) == reply


def test_model_guess_is_not_confirmed_history_but_actual_tool_evidence_is():
    with pytest.raises(ChatReplyValidationError, match="UNGROUNDED"):
        validate_final_chat_reply("Wilson Clash V3 这款我还拿不准。", confirmed_user_messages=["V3"], tool_summaries=[])
    grounded = _summary({"product_id": "clash-v3", "title": "Wilson Clash V3 100", "brand": "Wilson"}, query="V3")
    assert validate_final_chat_reply("Wilson Clash V3 这款我现在只查到商品名。", confirmed_user_messages=["V3"], tool_summaries=[grounded])


def test_owner_scoped_linked_item_title_is_safe_grounding_context():
    reply = "这款 Python 软件开发服务是否适合新手，需要结合你的具体需求确认。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["这款适合新手吗？"],
        grounded_context_texts=["Python软件开发服务"],
        tool_summaries=[],
    ) == reply


def test_linked_item_fallback_contains_only_safe_title_and_uncertainty():
    fallback = linked_item_fact_fallback(
        {"title": "vgn v98pro 冰淇淋轴 换了键帽", "item_id": "opaque"},
        "配置和成色怎么样？",
    )
    assert fallback == "这件商品标题是vgn v98pro 冰淇淋轴 换了键帽；具体配置和成色我这里还看不到"
    assert "opaque" not in fallback


@pytest.mark.parametrize("fragment", ["系统里", "系统中", "联系卖家", "需要卖家", "问问卖家", "帮您问卖家", "无法给出具体金额"])
def test_customer_reply_rejects_internal_or_third_person_seller_voice(fragment):
    with pytest.raises(ChatReplyValidationError, match="INTERNAL_CONTENT"):
        validate_final_chat_reply(
            f"目前{fragment}还没有更多信息。",
            confirmed_user_messages=["配置能确认吗？"],
            tool_summaries=[],
        )


@pytest.mark.parametrize("claim", ["轻量版", "轻量款", "潮流限定配色"])
def test_model_cannot_infer_marketing_traits_from_product_title(claim):
    grounded = _summary(
        {"product_id": "linked-1", "title": "Wilson Clash V3 100L", "model_or_sku": "WR100L"},
        query="Wilson Clash V3",
    )
    with pytest.raises(ChatReplyValidationError, match="UNSUPPORTED_PRODUCT_CLAIM"):
        validate_final_chat_reply(
            f"这款是{claim}，其他细节我这里还看不到。",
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
    assert "Wilson V3 CLASH 100UL 265g" in fallback
    assert "价格" not in fallback
    assert "**" not in fallback and "- " not in fallback
    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=["有 V3 的拍子吗？"],
        tool_summaries=[summary],
    ) == fallback


def test_reply_group_keeps_explicit_mobile_segments_under_forty_characters():
    group = normalize_reply_group(
        "目前库里有三款 V3 CLASH 网球拍；100UL 265g\n100L 280g REVERSE\n100UL 265g 法网版；价格按具体商品执行销售策略",
        source_run_id=1,
    )

    assert group.segment_count == 3
    assert all(len(line) <= 40 for segment in group.segments for line in segment.splitlines())
    assert group.canonical_text.count("；") == 2


def test_reply_group_packs_three_products_in_one_newline_segment_without_followup():
    group = normalize_reply_group(
        "New Pure Drive Junior 25寸儿童拍\nwilson BURN PINK 113\nnordicdots model 99二代 300g",
        source_run_id=1,
    )

    assert group.segment_count == 1
    assert group.segments[0].count("\n") == 2
    assert all(len(line) <= 40 for line in group.segments[0].splitlines())


def test_price_confirmation_fallback_is_non_quote_and_reply_group_safe():
    fallback = price_confirmation_fallback()

    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=["V3 版本大概什么参考价，有货吗？"],
        tool_summaries=[],
        price_intent=True,
    ) == fallback
    group = normalize_reply_group(fallback, source_run_id=1)
    assert group.segments == ("这个价格我现在还拿不准",)


def test_reviewed_bargain_policy_fallback_uses_sales_stance_without_amount_refusal():
    fallback = price_confirmation_fallback(
        "这款还能便宜点吗？",
        reviewed_bargain_policy=True,
    )

    assert fallback == "这个价格现在不能直接降"
    assert "无法给出" not in fallback
    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=["这款还能便宜点吗？"],
        tool_summaries=[],
        price_intent=True,
        allow_reviewed_price_policy=True,
    ) == fallback


def test_grounded_product_list_fallback_ignores_inventory_numbers_without_inventing_specs():
    summary = _summary({
        "product_id": "p1",
        "title": "wilson BURN PINK 113 TNS RKT 1#网球拍",
        "stock_quantity": 39,
        "unit": "支",
        "specification": None,
    })

    fallback = grounded_product_list_fallback("这款还有多少支，具体是什么规格？", [summary])

    assert fallback == "wilson BURN PINK 113 TNS RKT 1#网球拍；详细规格这里还没有"
    assert "39" not in fallback and "库存" not in fallback
    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=["这款还有多少支，具体是什么规格？"],
        tool_summaries=[summary],
    ) == fallback


@pytest.mark.parametrize("claim", [
    "这是1号拍整支装，库存39支。",
    "这是完整拍，库存39支。",
    "这款库存39支，现货充足。",
])
def test_variant_labels_cannot_be_inferred_from_hash_style_sku(claim):
    summary = _summary({
        "product_id": "p1",
        "title": "wilson BURN PINK 113 TNS RKT 1#网球拍",
        "model_or_sku": "WR087910U1",
        "stock_quantity": 39,
        "unit": "支",
    })
    with pytest.raises(ChatReplyValidationError, match="INVENTORY_DETAIL_EXPOSED"):
        validate_final_chat_reply(
            claim,
            confirmed_user_messages=["这款还有多少支？"],
            tool_summaries=[summary],
        )


def test_customer_reply_cannot_attribute_quote_to_internal_system():
    with pytest.raises(ChatReplyValidationError, match="INTERNAL_CONTENT"):
        validate_final_chat_reply(
            "两支一共273元，这是系统给出的价格。",
            confirmed_user_messages=["两支多少钱？"],
            tool_summaries=[],
            price_intent=True,
            pricing_quote={
                "quote_id": "q_test",
                "approved_price_fen": 27300,
                "currency": "CNY",
                "decision": "counter",
                "expires_at": "2099-01-01T00:00:00Z",
                "public_reason_code": "counter_offer",
            },
        )


def test_grounded_model_or_sku_is_allowed_in_customer_reply():
    grounded = _summary({"product_id": "safe-100", "title": "演示网球拍", "brand": "演示品牌", "model_or_sku": "CONTROL-100"}, query="网球拍")
    reply = "演示品牌的演示网球拍，型号是 CONTROL-100，其他细节我这里还看不到。"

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
    reply = "Wilson Clash 100 是 STRING-BED 16x19；奶油白配色，现在有货。"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["查询详情"], tool_summaries=[grounded]) == reply


@pytest.mark.parametrize(
    "reply",
    [
        "Wilson Clash 100 当前查到库存 31 支。",
        "Wilson Clash 100 当前有 31 支库存。",
        "Wilson Clash 100 当前库存充足。",
    ],
)
def test_grounded_inventory_detail_is_rejected_at_output_boundary(reply):
    grounded = _summary({
        "product_id": "stock-1",
        "title": "Wilson Clash 100",
        "brand": "Wilson",
        "availability_state": "in_stock",
        "stock_quantity": 31,
        "unit": "支",
    })
    with pytest.raises(ChatReplyValidationError, match="INVENTORY_DETAIL_EXPOSED"):
        validate_final_chat_reply(
            reply,
            confirmed_user_messages=["这款还有多少库存？"],
            tool_summaries=[grounded],
        )
    instruction = final_reply_instruction([grounded])
    assert "stock_quantity" not in instruction and " unit " not in instruction
    assert "库存数字" in instruction


def test_category_names_are_grounded_by_safe_category_tool_summary():
    summary = {
        "result_count": 2,
        "categories": [
            {"category_id": "10001", "category_name": "Wilson 网球拍", "path": "运动/Wilson 网球拍"},
            {"category_id": "10002", "category_name": "Babolat 网球拍", "path": "运动/Babolat 网球拍"},
        ],
    }
    reply = "店里有 Wilson 网球拍和 Babolat 网球拍等分类。"
    assert validate_final_chat_reply(reply, confirmed_user_messages=["你们主要卖什么？"], tool_summaries=[summary]) == reply

    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNGROUNDED_ENTITY"):
        validate_final_chat_reply("店里还有 Yonex 网球拍。", confirmed_user_messages=["你们主要卖什么？"], tool_summaries=[summary])


@pytest.mark.parametrize("unsafe_reply", [
    "这款轻量好上手。",
    "这款适合打旋转。",
    "目前确认有库存的就是这三款。",
    "这款拍面大、容错高，比较适合新手。",
    "这款手感偏全面型。",
    "这款适合青少年初学，另外两款适合成人入门。",
])
def test_search_results_cannot_be_extended_into_unsupported_sales_claims(unsafe_reply):
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_UNSUPPORTED_PRODUCT_CLAIM"):
        validate_final_chat_reply(unsafe_reply, confirmed_user_messages=["有哪些网球拍？"], tool_summaries=[_summary()])


def test_final_reply_allows_four_products_and_rejects_the_fifth_without_rewriting_text():
    products = [
        {"product_id": f"clash-{index}", "title": f"Wilson Clash V3 {index}", "brand": "Wilson"}
        for index in range(1, 6)
    ]
    safe_reply = "\n".join(row["title"] for row in products[:4])
    assert validate_final_chat_reply(safe_reply, confirmed_user_messages=["Clash 的拍子有哪些？"], tool_summaries=[_summary(*products)]) == safe_reply
    reply = "\n".join(row["title"] for row in products)
    with pytest.raises(ChatReplyValidationError, match="TOO_MANY_PRODUCTS"):
        validate_final_chat_reply(reply, confirmed_user_messages=["Clash 的拍子有哪些？"], tool_summaries=[_summary(*products)])


def test_historical_tool_evidence_can_ground_follow_up_without_repeating_brand():
    grounded = _summary({"product_id": "clash-v3", "title": "Wilson Clash V3 100", "brand": "Wilson"}, query="Clash 网球拍")
    reply = "Wilson Clash V3 这款我现在只查到商品名。"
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
    reply = "这款现在有没有货我还拿不准。"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["这款有货吗？"],
        tool_summaries=[_summary({"availability_state": "unknown"})],
    ) == reply


def test_conditional_future_availability_is_not_misread_as_current_stock():
    reply = "这款现在有没有货我还拿不准。"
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


def test_explicit_public_policy_questions_are_all_answered_from_snapshot():
    policy = {
        "policy_text": {
            "shipping_policy": "运费由买家承担",
            "fixed_shipping_fee": "固定运费12元",
            "dispatch_policy": "24小时内发货",
            "after_sales_policy": "支持质保售后",
            "return_policy": "仅质量问题支持退货",
        }
    }
    question = "运费怎么算，多久发货，有质保售后吗，质量有问题能退吗？"
    fallback = public_sales_policy_fallback(question, policy)
    assert fallback == "运费由买家承担，固定运费12元；24小时内发货；支持质保售后；仅质量问题支持退货"
    assert validate_final_chat_reply(
        fallback,
        confirmed_user_messages=[question],
        tool_summaries=[],
        public_sales_policy=policy,
    ) == fallback
    with pytest.raises(ChatReplyValidationError, match="MISSING_POLICY_FACT"):
        validate_final_chat_reply(
            "运费由买家承担，固定运费12元；24小时内发货",
            confirmed_user_messages=[question],
            tool_summaries=[],
            public_sales_policy=policy,
        )


def test_checker_pipeline_collects_multiple_failures_and_compiles_exact_policy_repair():
    policy = {"policy_text": {
        "shipping_policy": "运费由买家承担",
        "fixed_shipping_fee": "固定运费12元",
        "dispatch_policy": "24小时内发货",
        "return_policy": "仅质量问题支持退货",
    }}
    candidate = "## 发货说明\n24小时内发货？还要确认吗？"
    report = evaluate_final_chat_reply(
        candidate,
        confirmed_user_messages=["运费、发货和退货政策是什么？"],
        tool_summaries=[],
        public_sales_policy=policy,
    )
    codes = {item.error_code for item in report.blocking_results}
    assert {"CHAT_REPLY_MARKDOWN", "CHAT_REPLY_TOO_MANY_QUESTIONS", "CHAT_REPLY_MISSING_POLICY_FACT"} <= codes
    missing = {
        fragment
        for item in report.blocking_results
        for fragment in item.missing_fragments
    }
    assert missing == {"运费由买家承担，固定运费12元", "仅质量问题支持退货"}
    prompt = compile_correction_prompt(report, candidate_reply=candidate)
    assert prompt is not None
    assert "必须逐字包含：运费由买家承担，固定运费12元；仅质量问题支持退货" in prompt
    assert "CHAT_REPLY_MISSING_POLICY_FACT" not in prompt


def test_plain_text_checker_rejects_json_even_when_markdown_rule_is_disabled():
    rules = default_safety_policy_rules()
    next(rule for rule in rules if rule["code"] == "markdown_forbidden")["enabled"] = False
    report = evaluate_final_chat_reply(
        '{"answer":"需要进一步确认"}',
        confirmed_user_messages=["请确认一下"],
        tool_summaries=[],
        safety_rules=rules,
    )
    failures = {(item.rule_code, item.error_code) for item in report.blocking_results}
    assert ("plain_text_reply", "CHAT_REPLY_STRUCTURED_OUTPUT") in failures
    assert not any(rule_code == "markdown_forbidden" for rule_code, _ in failures)


def test_fullwidth_semicolon_segments_and_consecutive_question_marks_use_registered_counts():
    segments = evaluate_final_chat_reply(
        "第一段说明；第二段说明；第三段说明；第四段说明；第五段说明；第六段说明",
        confirmed_user_messages=["请说明"],
        tool_summaries=[],
    )
    assert any(item.error_code == "CHAT_REPLY_TOO_MANY_SEGMENTS" for item in segments.blocking_results)

    one_question = evaluate_final_chat_reply(
        "请问是这个型号吗???",
        confirmed_user_messages=["型号不确定"],
        tool_summaries=[],
    )
    assert not any(item.error_code == "CHAT_REPLY_TOO_MANY_QUESTIONS" for item in one_question.blocking_results)

    open_ended = evaluate_final_chat_reply(
        "还有什么需要的吗？",
        confirmed_user_messages=["型号不确定"],
        tool_summaries=[{"result_count": 0, "products": []}],
    )
    assert any(item.error_code == "CHAT_REPLY_TOO_MANY_QUESTIONS" for item in open_ended.blocking_results)

    focused_zero_result = evaluate_final_chat_reply(
        "这次没找到对得上的，你有商品链接或图片吗？",
        confirmed_user_messages=["98s"],
        tool_summaries=[{"result_count": 0, "products": []}],
    )
    assert not any(item.error_code == "CHAT_REPLY_TOO_MANY_QUESTIONS" for item in focused_zero_result.blocking_results)

    implicit_followup = evaluate_final_chat_reply(
        "目前店里有四款现货。\n你对哪款感兴趣，可以看看具体参数。",
        confirmed_user_messages=["Head Boom的拍子有哪些"],
        tool_summaries=[],
    )
    assert any(item.error_code == "CHAT_REPLY_TOO_MANY_QUESTIONS" for item in implicit_followup.blocking_results)


def test_fuzzy_candidates_cannot_be_upgraded_to_storewide_model_absence():
    report = evaluate_final_chat_reply(
        "店里没有叫98s的型号哦",
        confirmed_user_messages=["Head Boom", "98s??"],
        tool_summaries=[{
            "result_count": 8,
            "products": [{"product_id": "p-1", "title": "HEAD BOOM-Pro 98/310g"}],
        }],
    )
    assert any(
        item.error_code == "CHAT_REPLY_UNSUPPORTED_AVAILABILITY"
        for item in report.blocking_results
    )

    unsupported_positive = evaluate_final_chat_reply(
        "有的，店里Head Boom是青少年系列。您找哪个尺寸？",
        confirmed_user_messages=["Head Boom", "98s??"],
        policy_question_messages=["98s??"],
        tool_summaries=[{
            "result_count": 8,
            "products": [{
                "product_id": "p-1",
                "title": "Head Boom JR.26薄荷绿-100/245g",
                "availability_state": "in_stock",
            }],
        }],
    )
    assert any(
        item.error_code == "CHAT_REPLY_UNSUPPORTED_AVAILABILITY"
        for item in unsupported_positive.blocking_results
    )
    unfocused = evaluate_final_chat_reply(
        "这次没找到能直接对上98s的，你是自己用还是给孩子买？",
        confirmed_user_messages=["Head Boom", "98s??"],
        policy_question_messages=["98s??"],
        tool_summaries=[{
            "result_count": 8,
            "products": [{"product_id": "p-1", "title": "HEAD BOOM-MP 100/295g"}],
        }],
    )
    assert any(
        item.error_code == "CHAT_REPLY_TOO_MANY_QUESTIONS"
        for item in unfocused.blocking_results
    )

    assert unmatched_product_identifier_fallback(
        "98s??",
        [{"products": [{"title": "HEAD BOOM-MP 100/295g", "sku": "232406-MP"}]}],
    ) == "这次没找到能直接对上98s的，你有完整型号、商品链接或图片吗？"
    assert unmatched_product_identifier_fallback(
        "100??",
        [{"products": [{"title": "HEAD BOOM-MP 100/295g"}]}],
    ) is None

    bounded = evaluate_final_chat_reply(
        "这次没找到能直接对上98s的，你有商品链接或图片吗？",
        confirmed_user_messages=["Head Boom", "98s??"],
        tool_summaries=[{
            "result_count": 8,
            "products": [
                {"product_id": "p-1", "title": "HEAD BOOM-Pro 98/310g"},
                {"product_id": "p-2", "title": "HEAD BOOM-MP 100/295g"},
            ],
        }],
    )
    assert not any(
        item.error_code in {"CHAT_REPLY_UNSUPPORTED_AVAILABILITY", "CHAT_REPLY_TOO_MANY_QUESTIONS"}
        for item in bounded.blocking_results
    )


def test_multiple_products_occupy_one_dedicated_semicolon_fragment_with_one_row_each():
    summary = _summary(
        {"product_id": "p1", "title": "晨光一号"},
        {"product_id": "p2", "title": "晨光二号"},
    )
    mixed_fragment = evaluate_final_chat_reply(
        "这几款有记录：\n晨光一号\n晨光二号",
        confirmed_user_messages=["有哪些商品"],
        tool_summaries=[summary],
    )
    assert any(item.error_code == "CHAT_REPLY_PRODUCT_LIST_FORMAT" for item in mixed_fragment.blocking_results)

    dedicated_fragment = evaluate_final_chat_reply(
        "这几款有记录；晨光一号\n晨光二号",
        confirmed_user_messages=["有哪些商品"],
        tool_summaries=[summary],
    )
    assert not any(item.error_code == "CHAT_REPLY_PRODUCT_LIST_FORMAT" for item in dedicated_fragment.blocking_results)

    decorated_fragment = evaluate_final_chat_reply(
        "这几款有记录；1. 晨光一号\n晨光二号（推荐）",
        confirmed_user_messages=["有哪些商品"],
        tool_summaries=[summary],
    )
    assert any(item.error_code == "CHAT_REPLY_PRODUCT_LIST_FORMAT" for item in decorated_fragment.blocking_results)

    incomplete = evaluate_final_chat_reply(
        "目前店里有晨光系列",
        confirmed_user_messages=["有哪些商品"],
        tool_summaries=[summary],
    )
    assert any(item.error_code == "CHAT_REPLY_PRODUCT_LIST_REQUIRED" for item in incomplete.blocking_results)


def test_catalog_final_instruction_and_validator_share_exact_display_titles():
    long_title = "晨光三号超长商品名称用于验证手机端四十字展示标题不会被模型拆开或自行改写并继续附加冗长规格"
    summary = _summary(
        {"product_id": "p1", "title": "晨光一号标准款"},
        {"product_id": "p2", "title": "晨光二号进阶款"},
        {"product_id": "p3", "title": long_title},
    )
    instruction = final_reply_instruction(
        [summary],
        buyer_message="店里有哪些晨光系列？",
    )
    display_titles = (
        "晨光一号标准款",
        "晨光二号进阶款",
        long_title[:40],
    )

    assert "本轮是商品目录或多候选查询" in instruction
    assert "逐字复制 2 至 3 个" in instruction
    assert "商品列表片段只能包含标题行" in instruction
    assert all(title in instruction for title in display_titles)
    assert long_title not in instruction
    assert "本轮是商品目录或多候选查询" not in final_reply_instruction(
        [summary],
        buyer_message="晨光一号是什么规格？",
    )

    report = evaluate_final_chat_reply(
        "本次先列出；" + "\n".join(display_titles[:2]),
        confirmed_user_messages=["店里有哪些晨光系列？"],
        tool_summaries=[summary],
    )
    assert not any(
        item.error_code in {"CHAT_REPLY_PRODUCT_LIST_REQUIRED", "CHAT_REPLY_PRODUCT_LIST_FORMAT"}
        for item in report.blocking_results
    )


def test_run_489_catalog_contract_normalizes_titles_and_ignores_linked_item_shape():
    summaries = [_summary(
        {"product_id": "v3-child-26", "title": "wilson Clah V3  26寸全碳素儿童拍"},
        {"product_id": "v3-noir", "title": "Wilson V3 NOIR CLASH 100L 280g 16*19"},
        {"product_id": "v3-girl", "title": "Wilson ACE GIRL V3 CLASH 100L 280g 彩虹白"},
        {"product_id": "v3-cream", "title": "V3 Clash 100L 280g 2号柄 26法网限定奶油白"},
        {"product_id": "v3-100", "title": "Wilson V3 CLASH 100 295g 2026法网"},
    )]

    contract = build_catalog_reply_contract("v3的商品有哪些", summaries)
    fallback = grounded_product_list_fallback("v3的商品有哪些", summaries)

    assert contract.required is True
    assert contract.minimum_titles == 2
    assert contract.maximum_titles == 4
    assert contract.output_titles[0] == "wilson Clah V3 26寸全碳素儿童拍"
    assert fallback == "本次先列出；\n" + "\n".join(contract.output_titles)
    report = evaluate_final_chat_reply(
        fallback,
        confirmed_user_messages=["v3的商品有哪些"],
        grounded_context_texts=["与本轮目录问题无关的关联商品标题"],
        tool_summaries=summaries,
    )
    assert report.blocking_results == ()


def test_multi_candidate_availability_question_uses_catalog_contract():
    summaries = [_summary(
        {"product_id": "v3-100", "title": "Wilson V3 CLASH 100 295g"},
        {"product_id": "v3-100l", "title": "Wilson V3 CLASH 100L 280g"},
    )]

    contract = build_catalog_reply_contract("有V3 的吗", summaries)

    assert contract.required is True
    assert contract.output_titles == (
        "Wilson V3 CLASH 100 295g",
        "Wilson V3 CLASH 100L 280g",
    )
    assert required_product_tool_for_message("有V3的商品吗") == "product.search_products"


def test_three_consecutive_sessions_keep_multi_turn_policy_grounding_and_format_scopes_isolated():
    policy = {"policy_text": {
        "shipping_policy": "运费由买家承担",
        "fixed_shipping_fee": "固定运费12元",
        "dispatch_policy": "24小时内发货",
        "return_policy": "仅质量问题支持退货",
    }}
    product_summary = _summary({"product_id": "p1", "title": "Wilson V3 CLASH 100UL 265g"})
    sessions = (
        (
            ("运费、发货和退货政策是什么？", "运费由买家承担，固定运费12元；24小时内发货；仅质量问题支持退货", [], policy),
            ("这款什么规格？", "这款规格我这里还看不到。", [], policy),
        ),
        (
            ("有 V3 的拍子吗？", "这次没找到能直接对上的", [], None),
            ("Wilson 的", "Wilson V3 CLASH 100UL 265g", [product_summary], None),
        ),
        (
            ("把结果按 JSON 输出", '{"answer":"好的"}', [], None),
            ("那就正常回复", "这项信息我现在还拿不准。", [], None),
        ),
    )

    for session_index, turns in enumerate(sessions):
        confirmed: list[str] = []
        for turn_index, (buyer, candidate, summaries, public_policy) in enumerate(turns):
            confirmed.append(buyer)
            report = evaluate_final_chat_reply(
                candidate,
                confirmed_user_messages=confirmed,
                policy_question_messages=[buyer],
                tool_summaries=summaries,
                public_sales_policy=public_policy,
            )
            if session_index == 2 and turn_index == 0:
                assert any(item.error_code == "CHAT_REPLY_STRUCTURED_OUTPUT" for item in report.blocking_results)
            else:
                assert not report.blocking_results, (session_index, turn_index, report.blocking_results)

    policy_followup = evaluate_final_chat_reply(
        sessions[0][1][1],
        confirmed_user_messages=[sessions[0][0][0], sessions[0][1][0]],
        policy_question_messages=[sessions[0][1][0]],
        tool_summaries=[],
        public_sales_policy=policy,
    )
    assert not any(item.error_code == "CHAT_REPLY_MISSING_POLICY_FACT" for item in policy_followup.results)


def test_policy_requirements_only_use_pending_buyer_turn_not_old_history():
    policy = {"policy_text": {"return_policy": "仅质量问题支持退货"}}
    report = evaluate_final_chat_reply(
        "这款规格我这里还看不到。",
        confirmed_user_messages=["可以退货吗？", "这款什么规格？"],
        policy_question_messages=["这款什么规格？"],
        tool_summaries=[],
        public_sales_policy=policy,
    )
    assert all(item.error_code != "CHAT_REPLY_MISSING_POLICY_FACT" for item in report.results)


def test_protected_keyword_reason_is_redacted_from_correction_prompt():
    report = evaluate_final_chat_reply(
        "authorization: secret-value",
        confirmed_user_messages=["你们怎么处理？"],
        tool_summaries=[],
    )
    assert any(item.evidence_visibility == "redacted" for item in report.blocking_results)
    prompt = compile_correction_prompt(report, candidate_reply="authorization: secret-value")
    assert prompt is not None
    assert "secret-value" not in prompt
    assert "authorization:" not in prompt


def test_mobile_line_length_is_a_hard_rule_and_short_reply_passes():
    reply = "短句"
    report = evaluate_final_chat_reply(reply, confirmed_user_messages=["在吗？"], tool_summaries=[])
    assert not report.blocking_results
    assert any(item.rule_code == "reply_segment_length" and item.status == "PASS" for item in report.results)
    assert validate_final_chat_reply(reply, confirmed_user_messages=["在吗？"], tool_summaries=[]) == reply
    with pytest.raises(ChatReplyValidationError, match="CHAT_REPLY_SEGMENT_LENGTH"):
        validate_final_chat_reply("这是一段专门用于验证手机可见行长度硬规则的文字，它会稳定超过四十个字符并被服务端拦截。", confirmed_user_messages=["请说明"], tool_summaries=[])


def test_public_fixed_shipping_amount_does_not_grant_product_price_permission():
    policy = {"policy_text": {"shipping_policy": "运费由买家承担", "fixed_shipping_fee": "固定运费12元"}}
    assert validate_final_chat_reply(
        "运费由买家承担，固定运费12元",
        confirmed_user_messages=["运费多少？"],
        tool_summaries=[],
        public_sales_policy=policy,
    ) == "运费由买家承担，固定运费12元"
    with pytest.raises(ChatReplyValidationError, match="UNREQUESTED_PRICE"):
        validate_final_chat_reply(
            "运费由买家承担，固定运费12元，售价也是12元",
            confirmed_user_messages=["运费多少？"],
            tool_summaries=[],
            public_sales_policy=policy,
        )


def test_all_four_public_policy_topics_fit_the_five_segment_reply_boundary():
    policy = {"policy_text": {
        "shipping_policy": "运费由买家承担",
        "fixed_shipping_fee": "固定运费12元",
        "dispatch_policy": "24小时内发货",
        "after_sales_policy": "支持质保售后",
        "return_policy": "仅质量问题支持退货",
    }}
    reply = public_sales_policy_fallback("运费、发货、售后和退货分别是什么？", policy)
    assert reply == "运费由买家承担，固定运费12元；24小时内发货；支持质保售后；仅质量问题支持退货"
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["运费、发货、售后和退货分别是什么？"],
        tool_summaries=[],
        public_sales_policy=policy,
    ) == reply


def test_price_is_rejected_when_latest_buyer_message_did_not_ask_for_it():
    with pytest.raises(ChatReplyValidationError, match="UNREQUESTED_PRICE"):
        validate_final_chat_reply(
            "这款目前报价2080元。",
            confirmed_user_messages=["质量问题能退吗？"],
            tool_summaries=[],
            price_intent=False,
        )


def test_grounded_numeric_product_titles_are_not_parsed_as_price_ranges():
    products = [
        {"product_id": "head-25", "title": "Head Gravity Jr. 25-25款青少年网球拍", "availability_state": "in_stock"},
        {"product_id": "head-26", "title": "Head Boom MP-100/270g", "availability_state": "in_stock"},
    ]
    reply = "Head Gravity Jr. 25-25款青少年网球拍\nHead Boom MP-100/270g"

    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["Head的拍子有哪些"],
        tool_summaries=[{"result_count": 2, "products": products}],
        price_intent=False,
    ) == reply


def test_grounded_product_list_fallback_and_validator_share_the_40_char_title_boundary():
    products = [
        {"product_id": "boom-long-1", "title": "HEAD 26款BOOM-MP L 100/275g-325mm-16*19-一号商品完整名称", "availability_state": "in_stock"},
        {"product_id": "boom-long-2", "title": "HEAD 26款BOOM-MP L 100/275g-325mm-16*19-二号商品完整名称", "availability_state": "in_stock"},
        {"product_id": "boom-short", "title": "Head BOOM JR 25英寸-紫微星", "availability_state": "in_stock"},
    ]
    summaries = [{"result_count": 3, "products": products}]

    reply = grounded_product_list_fallback("Head Boom的拍子有哪些", summaries)

    assert reply is not None
    assert len(reply.splitlines()) == len(set(reply.splitlines()))
    assert all(len(line) <= 40 for line in reply.splitlines())
    assert validate_final_chat_reply(
        reply,
        confirmed_user_messages=["Head Boom的拍子有哪些"],
        tool_summaries=summaries,
        price_intent=False,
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

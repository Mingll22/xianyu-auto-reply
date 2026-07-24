from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from common.agent.context_builder import ContextHistoryMessage, merge_context_history, stable_prefix_hash
from common.agent.policies import (
    ReplyGroupError,
    SAFETY_REGISTRY_VERSION,
    default_safety_policy_rules,
    normalize_reply_group,
    public_sales_policy_snapshot,
    reconcile_safety_validation_checks,
    render_public_sales_policy_prompt,
    safety_rule_codes_for_validation_code,
    safety_policy_hash,
    upgrade_safety_policy_rules,
    validate_safety_policy_rules,
    render_safety_policy_prompt,
)
from common.agent.prompts import PLATFORM_BASE_PROMPT, build_effective_system_prompt, business_prompt_duplicate_warnings
from common.agent.pricing import PricingError, PricingPolicyEngine, aggregate_cost_basis_fen, minimum_sale_price_fen
from common.schemas.pricing import PricingPolicyInput
from common.schemas.product_intelligence import ProductSearchInput, derive_category_semantics
from common.services.agent_global_service import AgentObservabilityService


def test_cost_markup_v1_uses_max_positive_without_float_math() -> None:
    result = aggregate_cost_basis_fen(
        {"recprice": "80.00", "costprice": "102.35", "dprecprice": "0", "preprice": "-1"},
        ("recprice", "costprice", "dprecprice", "preprice"),
    )
    assert result == 10_235
    assert minimum_sale_price_fen(result, 1_000, 5_000, 1_200) == 16_435


def test_cost_markup_policy_accepts_required_10_20_30_stage_ordering() -> None:
    policy = PricingPolicyInput(
        enabled=True,
        pricing_basis_mode="cost_markup_v1",
        selected_cost_fields_json=["recprice", "costprice", "dprecprice", "preprice"],
        cost_mapping_name="protected_cost_candidates_v1",
        minimum_profit_rate_bps=1_000,
        target_profit_rate_min_bps=2_000,
        target_profit_rate_max_bps=3_000,
        shipping_cost_fen=0,
        min_absolute_profit_fen=5_000,
        initial_target_margin_bps=3_000,
        counter_target_margin_bps=2_000,
        final_target_margin_bps=1_000,
        initial_markup_bps=3_000,
        counter_markup_bps=2_000,
        final_markup_bps=1_000,
        quote_ttl_seconds=900,
        price_freshness_seconds=86_400,
        max_quantity=100,
    )
    assert policy.initial_markup_bps == 3_000
    assert policy.counter_markup_bps == 2_000
    assert policy.final_markup_bps == 1_000


@pytest.mark.asyncio
async def test_stale_price_source_creates_public_manual_review_quote() -> None:
    policy = SimpleNamespace(
        platform_user_id=2, version=3, enabled=True, currency="CNY",
        pricing_basis_mode="cost_markup_v1",
        selected_cost_fields_json=["recprice"], cost_aggregation_rule="max_positive",
        cost_mapping_name="protected_cost_candidates_v1",
        minimum_profit_rate_bps=1_000, target_profit_rate_min_bps=2_000,
        target_profit_rate_max_bps=3_000, initial_markup_bps=3_000,
        counter_markup_bps=2_000, final_markup_bps=1_000,
        min_absolute_profit_fen=5_000, shipping_cost_fen=0,
        quote_ttl_seconds=900, price_freshness_seconds=86_400,
        max_quantity=100, max_auto_negotiation_rounds=2,
        below_floor_action="manual_review", invalid_price_action="manual_review",
    )

    class Result:
        def __init__(self, value): self.value = value
        def scalar_one_or_none(self): return self.value

    class Session:
        def __init__(self): self.select_values = [policy, None]; self.added = []
        async def execute(self, statement):
            return Result(self.select_values.pop(0)) if getattr(statement, "is_select", False) else Result(None)
        def add(self, value): self.added.append(value)
        async def flush(self): return None

    now = datetime(2026, 7, 15, tzinfo=timezone.utc)
    session = Session()
    engine = PricingPolicyEngine(
        session,
        price_resolver=lambda **_kwargs: _async_value({"cost_basis_fen": 10_000, "freshness_at": now - timedelta(days=2)}),
    )
    quote = await engine.quote(
        platform_user_id=2, conversation_id=7, debug_session_id="debug-1", run_id=11,
        product_id="p-1", quantity=1, negotiation_stage="initial", buyer_offer_fen=None,
        grounded_product_ids={"p-1"}, source=SimpleNamespace(id=9, enabled=True, version=8), now=now,
    )
    assert quote.decision == "manual_review"
    assert quote.approved_price_fen is None
    assert quote.public_reason_code == "price_requires_confirmation"
    assert session.added[0].private_hard_floor_fen is None


@pytest.mark.asyncio
async def test_quote_applies_wholesale_markup_to_total_quantity() -> None:
    policy = SimpleNamespace(
        platform_user_id=2, version=3, enabled=True, currency="CNY",
        pricing_basis_mode="cost_markup_v1", selected_cost_fields_json=["preprice"],
        cost_aggregation_rule="max_positive", cost_mapping_name="protected_cost_candidates_v1",
        minimum_profit_rate_bps=1_000, target_profit_rate_min_bps=2_000,
        target_profit_rate_max_bps=3_000, initial_markup_bps=3_000,
        counter_markup_bps=2_000, final_markup_bps=1_000,
        min_absolute_profit_fen=5_000, shipping_cost_fen=0,
        quote_ttl_seconds=900, price_freshness_seconds=86_400,
        max_quantity=100, max_auto_negotiation_rounds=2,
        below_floor_action="manual_review", invalid_price_action="manual_review",
    )

    class Result:
        def __init__(self, value): self.value = value
        def scalar_one_or_none(self): return self.value

    class Session:
        def __init__(self): self.select_values = [policy, None]; self.added = []
        async def execute(self, statement):
            return Result(self.select_values.pop(0)) if getattr(statement, "is_select", False) else Result(None)
        def add(self, value): self.added.append(value)
        async def flush(self): return None

    now = datetime(2026, 7, 15, tzinfo=timezone.utc)
    session = Session()
    engine = PricingPolicyEngine(
        session,
        price_resolver=lambda **_kwargs: _async_value({"cost_basis_fen": 10_000, "freshness_at": now}),
    )
    quote = await engine.quote(
        platform_user_id=2, conversation_id=7, debug_session_id="debug-1", run_id=11,
        product_id="p-1", quantity=2, negotiation_stage="initial", buyer_offer_fen=None,
        grounded_product_ids={"p-1"}, source=SimpleNamespace(id=9, enabled=True, version=8), now=now,
    )

    assert quote.approved_price_fen == 26_000
    assert session.added[0].private_cost_fen == 20_000
    assert session.added[0].quantity == 2


async def _async_value(value):
    return value


@pytest.mark.parametrize("values", [{}, {"recprice": "0"}, {"recprice": "-1"}, {"recprice": None}])
def test_cost_basis_rejects_missing_zero_and_negative_values(values: dict[str, object]) -> None:
    with pytest.raises(PricingError, match="pricing_source_invalid"):
        aggregate_cost_basis_fen(values, ("recprice",))


def test_safety_registry_locks_system_rules_and_versions_defaults() -> None:
    rules = default_safety_policy_rules()
    assert SAFETY_REGISTRY_VERSION == "agent-safety-v11"
    assert len([rule for rule in rules if rule["hard_rule"]]) == 9
    hard_rule_count = len([rule for rule in rules if rule["hard_rule"]])
    assert all(rule["hard_rule"] for rule in rules[:hard_rule_count])
    assert all(not rule["hard_rule"] for rule in rules[hard_rule_count:])
    assert {rule["code"] for rule in rules} >= {
        "grounded_product_claims",
        "quote_bound_prices",
        "plain_text_reply",
        "single_clarifying_question",
        "technical_identity_forbidden",
        "human_customer_voice",
    }
    assert next(rule for rule in rules if rule["code"] == "technical_identity_forbidden")["hard_rule"] is True
    tampered = [dict(rule) for rule in rules]
    next(rule for rule in tampered if rule["hard_rule"])["enabled"] = False
    with pytest.raises(ValueError, match="hard_rule_locked"):
        validate_safety_policy_rules(tampered)


def test_prompt_composition_renders_business_safety_and_sales_in_four_blocks() -> None:
    rules = default_safety_policy_rules()
    disabled = next(rule for rule in rules if rule["code"] == "markdown_forbidden")
    disabled["enabled"] = False
    hard = next(rule for rule in rules if rule["code"] == "grounded_product_claims")
    hard["owner_keywords"] = ["猜测品牌"]
    dynamic = render_safety_policy_prompt(rules)
    effective = build_effective_system_prompt("使用简洁语气。", rules, {
        "version": 4,
        "shipping_policy": "free_shipping",
        "shipping_bearer": "seller",
        "dispatch_policy": "within_24h",
        "after_sales_policy": "standard_support",
        "return_policy": "quality_issue_only",
    })
    assert "猜测品牌" in dynamic
    assert "不得使用 Markdown" not in dynamic
    assert "bounded_auto_correction" not in dynamic
    assert "host.docker.internal" not in dynamic
    assert len(dynamic) < 900
    assert effective.index(PLATFORM_BASE_PROMPT) < effective.index("使用简洁语气") < effective.index(dynamic) < effective.index("【销售策略动态注入】")
    assert "包邮" in effective
    assert "24小时内发货" in effective


def test_duplicate_prompt_warning_exposes_readable_rule_and_exact_match() -> None:
    marker = "商品名称、品牌、型号、SKU、分类、库存、规格和其他商品事实，只能来自商品查询工具"
    warnings = business_prompt_duplicate_warnings(f"事实规则：\n1. {marker}。")
    assert warnings == [{
        "rule_code": "grounded_product_claims",
        "rule_name": "商品声明必须有依据",
        "matched_text": marker,
        "message": "这段内容已由安全规则“商品声明必须有依据”统一管理，建议从静态业务提示词中删除。",
    }]


def test_legacy_free_text_safety_instruction_requires_explicit_migration() -> None:
    rules = default_safety_policy_rules()
    hard = next(rule for rule in rules if rule["code"] == "grounded_product_claims")
    hard["supplemental_model_instruction"] = "遇到缩写型号时先确认品牌"
    with pytest.raises(ValueError, match="legacy_safety_instruction_requires_migration"):
        validate_safety_policy_rules(rules)


def test_hard_rule_severity_is_locked_and_owner_keywords_are_additive() -> None:
    rules = default_safety_policy_rules()
    hard = next(rule for rule in rules if rule["code"] == "internal_instruction_redaction")
    hard["severity"] = "warning"
    hard["owner_keywords"] = ["内部暗号"]
    normalized = validate_safety_policy_rules(rules)
    saved = next(rule for rule in normalized if rule["code"] == hard["code"])
    assert saved["severity"] == "error"
    assert "authorization" in saved["system_required_keywords"]
    assert set(saved["effective_keywords"]) >= {"authorization", "内部暗号"}


def test_owner_keywords_only_exist_on_forbidden_term_checkers() -> None:
    rules = default_safety_policy_rules()
    for rule in rules:
        has_keyword_checker = "forbidden_terms" in rule["detection_contract"]["checker_types"]
        assert ("owner_keywords" in rule["editable_fields"]) is has_keyword_checker

    plain_text = next(rule for rule in rules if rule["code"] == "plain_text_reply")
    plain_text["owner_keywords"] = ["不应被接受"]
    with pytest.raises(ValueError, match="safety_rule_field_locked"):
        validate_safety_policy_rules(rules)


@pytest.mark.parametrize(
    "keywords",
    [
        ["AUTHORIZATION"],
        ["内部暗号", "内部暗号"],
    ],
)
def test_owner_keywords_reject_system_or_case_insensitive_duplicates(
    keywords: list[str],
) -> None:
    rules = default_safety_policy_rules()
    target = next(rule for rule in rules if rule["code"] == "internal_instruction_redaction")
    target["owner_keywords"] = keywords
    with pytest.raises(ValueError, match="safety_rule_keyword_duplicate"):
        validate_safety_policy_rules(rules)


@pytest.mark.parametrize(
    ("code", "field", "value"),
    [
        ("reply_segment_count", "value", 0),
        ("reply_segment_count", "value", 6),
        ("reply_total_length", "value", 39),
        ("reply_total_length", "value", 241),
        ("single_clarifying_question", "value", 2),
        ("bounded_auto_correction", "value", 2),
    ],
)
def test_safety_rule_parameters_reject_values_outside_registered_bounds(code: str, field: str, value: int) -> None:
    rules = default_safety_policy_rules()
    next(rule for rule in rules if rule["code"] == code)[field] = value
    with pytest.raises(ValueError, match="safety_rule_value_invalid"):
        validate_safety_policy_rules(rules)


def test_safety_rule_segment_length_rejects_inverted_range() -> None:
    rules = default_safety_policy_rules()
    target = next(rule for rule in rules if rule["code"] == "reply_segment_length")
    target.update(min_value=40, max_value=20)
    with pytest.raises(ValueError, match="safety_rule_value_invalid"):
        validate_safety_policy_rules(rules)


def test_v4_upgrade_locks_technical_identity_and_drops_unsupported_keywords() -> None:
    legacy = default_safety_policy_rules()
    technical = next(rule for rule in legacy if rule["code"] == "technical_identity_forbidden")
    technical.update(hard_rule=False, enabled=False, severity="warning")
    plain_text = next(rule for rule in legacy if rule["code"] == "plain_text_reply")
    plain_text["owner_keywords"] = ["旧版无效关键词"]

    upgraded = upgrade_safety_policy_rules(legacy, "agent-safety-v4")

    technical = next(rule for rule in upgraded if rule["code"] == "technical_identity_forbidden")
    plain_text = next(rule for rule in upgraded if rule["code"] == "plain_text_reply")
    assert technical["hard_rule"] is True and technical["enabled"] is True and technical["severity"] == "error"
    assert plain_text["owner_keywords"] == []


@pytest.mark.asyncio
async def test_identical_v5_safety_policy_save_does_not_bump_version() -> None:
    from app.api.routes.agent import update_safety_policy
    from common.schemas.agent_policy import SafetyPolicyInput

    rules = default_safety_policy_rules()
    row = SimpleNamespace(
        platform_user_id=7,
        version=4,
        registry_version=SAFETY_REGISTRY_VERSION,
        policy_hash=safety_policy_hash(rules),
        rules_json=rules,
        created_at=None,
        updated_at=None,
    )

    class Result:
        def scalar_one_or_none(self):
            return row

    class Session:
        commits = 0
        async def execute(self, _query):
            return Result()
        async def commit(self):
            self.commits += 1
        async def refresh(self, _row):
            raise AssertionError("no-op save must not refresh or write")

    session = Session()
    response = await update_safety_policy(
        SafetyPolicyInput(expected_version=4, overrides=[]),
        current=SimpleNamespace(id=7),
        session=session,
    )

    assert response.version == 4
    assert response.registry_version == SAFETY_REGISTRY_VERSION
    assert session.commits == 0


def test_safety_registry_keeps_definitions_fixed_and_persists_behavior_settings() -> None:
    rules = default_safety_policy_rules()
    editable = next(rule for rule in rules if rule["code"] == "reply_total_length")
    assert editable["example"]
    editable.update(
        name="限制整轮回复长度",
        description="合并后的客服回复不得超过配置的字符数。",
        example="上限为 160 字时，较长说明应提炼重点。",
        scope="mobile_reply",
        severity="warning",
        value=160,
        enabled=False,
    )

    normalized = validate_safety_policy_rules(rules)
    saved = next(rule for rule in normalized if rule["code"] == "reply_total_length")
    assert saved["name"] == "限制单次回复总字符数"
    assert saved["description"] != "合并后的客服回复不得超过配置的字符数。"
    assert saved["example"] != "上限为 160 字时，较长说明应提炼重点。"
    assert saved["scope"] == "format"
    assert saved["severity"] == "warning"
    assert saved["value"] == 160
    assert saved["enabled"] is False


def test_safety_registry_hydrates_new_detail_fields_for_legacy_rows() -> None:
    legacy_rules = default_safety_policy_rules()
    for rule in legacy_rules:
        rule.pop("example")

    normalized = validate_safety_policy_rules(legacy_rules)

    assert all(rule["example"] for rule in normalized)


def test_safety_registry_v2_upgrade_replaces_old_metadata_but_keeps_owner_values() -> None:
    legacy_rules = default_safety_policy_rules()
    target = next(rule for rule in legacy_rules if rule["code"] == "reply_total_length")
    target.update(name="旧名称", description="旧描述", enabled=False, value=120)

    upgraded = upgrade_safety_policy_rules(legacy_rules, "agent-safety-v1")
    current = next(rule for rule in upgraded if rule["code"] == "reply_total_length")

    assert current["name"] == "限制单次回复总字符数"
    assert current["description"] != "旧描述"
    assert current["example"]
    assert current["enabled"] is False
    assert current["value"] == 120


def test_v7_upgrade_aligns_legacy_reply_segments_with_four_product_contract() -> None:
    legacy_rules = default_safety_policy_rules()
    next(rule for rule in legacy_rules if rule["code"] == "reply_segment_count")["value"] = 3

    upgraded = upgrade_safety_policy_rules(legacy_rules, "agent-safety-v6")

    assert next(rule for rule in upgraded if rule["code"] == "reply_segment_count")["value"] == 5


def test_missing_policy_validation_is_owned_by_the_service_policy_rule() -> None:
    assert safety_rule_codes_for_validation_code("CHAT_REPLY_MISSING_POLICY_FACT") == (
        "policy_grounded_service_claims",
    )
    checks = reconcile_safety_validation_checks(
        [{"code": "policy_grounded_service_claims", "name": "服务承诺必须有策略依据", "status": "PASS"}],
        validation_code="CHAT_REPLY_MISSING_POLICY_FACT",
        failure_evidence="买家明确询问的公开销售政策",
    )
    assert checks == [{
        "code": "policy_grounded_service_claims",
        "name": "服务承诺必须有策略依据",
        "status": "FAIL",
        "error_code": "CHAT_REPLY_MISSING_POLICY_FACT",
        "check_object": "买家明确询问的公开销售政策",
    }]


@pytest.mark.asyncio
async def test_safety_policy_observability_reconciles_historical_all_pass_event() -> None:
    from app.api.routes.agent import get_safety_policy_observability

    event = SimpleNamespace(
        id=4113,
        run_id=433,
        safe_summary_json={
            "validation_code": "CHAT_REPLY_MISSING_POLICY_FACT",
            "failure_evidence": "买家明确询问的公开销售政策",
            "validation_checks": [
                {"code": rule["code"], "name": rule["name"], "status": "PASS"}
                for rule in default_safety_policy_rules()
            ],
        },
    )

    class Result:
        def scalars(self): return [event]

    class Session:
        async def execute(self, _statement): return Result()

    response = await get_safety_policy_observability(
        current=SimpleNamespace(id=7),
        session=Session(),
    )
    stats = next(
        item.stats for item in response.rules
        if item.rule_code == "policy_grounded_service_claims"
    )
    assert stats.total_count == 1
    assert stats.failed_count == 1
    assert stats.success_count == 0
    assert stats.success_rate == 0.0


@pytest.mark.asyncio
async def test_safety_rule_observability_aggregates_owner_scoped_rule_results() -> None:
    from app.api.routes.agent import get_safety_rule_observability

    now = datetime.now(timezone.utc)
    failed_event = SimpleNamespace(
        id=11, run_id=101, debug_session_id="debug-session-1", event_type="output_validation_failed", error_code="output_validation_failed", created_at=now,
        safe_summary_json={"candidate_answer": "这款肯定有货", "failure_fragment": "肯定有货", "validation_rules": [
            {"code": "grounded_product_claims", "status": "FAIL", "error_code": "CHAT_REPLY_UNSUPPORTED_AVAILABILITY"},
        ]},
    )
    passed_event = SimpleNamespace(
        id=10, run_id=100, debug_session_id=None, event_type="output_validation_completed", error_code=None, created_at=now - timedelta(minutes=1),
        safe_summary_json={"candidate_answer": "库存需要进一步确认", "validation_rules": [
            {"code": "grounded_product_claims", "status": "PASS"},
        ]},
    )
    run = SimpleNamespace(id=101, run_source="debug_console", model="deepseek-chat", safety_policy_version=3)
    request = SimpleNamespace(run_id=101, safe_summary_json={"user_message": "这个现在有货吗？"})

    class Result:
        def __init__(self, values): self.values = values
        def scalars(self): return self.values

    class Session:
        def __init__(self): self.results = iter(([failed_event, passed_event], [run], [request]))
        async def execute(self, _statement): return Result(next(self.results))

    response = await get_safety_rule_observability(
        "grounded_product_claims", page=1, page_size=10, status="FAIL",
        current=SimpleNamespace(id=7), session=Session(),
    )

    assert response.stats.evaluated_count == 2
    assert response.stats.pass_count == 1
    assert response.stats.violation_count == 1
    assert response.stats.pass_rate == 50.0
    assert response.total == 1
    assert response.items[0].consultation == "这个现在有货吗？"
    assert response.items[0].candidate_answer == "这款肯定有货"


def test_public_sales_policy_snapshot_excludes_private_pricing_fields() -> None:
    snapshot = public_sales_policy_snapshot(
        {
            "version": 4,
            "shipping_policy": "unconfirmed",
            "shipping_bearer": "unconfirmed",
            "dispatch_policy": "unconfirmed",
            "after_sales_policy": "manual_confirmation",
            "return_policy": "manual_confirmation",
            "selected_cost_fields_json": ["recprice"],
            "minimum_profit_rate_bps": 1_000,
            "min_absolute_profit_fen": 5_000,
        }
    )
    text = str(snapshot).casefold()
    assert snapshot["shipping_policy"] == "unconfirmed"
    assert "recprice" not in text
    assert "profit" not in text
    assert "5000" not in text


def test_sales_policy_choices_are_runtime_visible_as_business_text() -> None:
    policy = PricingPolicyInput(
        min_absolute_profit_fen=0,
        initial_target_margin_bps=0,
        counter_target_margin_bps=0,
        final_target_margin_bps=0,
        quote_ttl_seconds=900,
        price_freshness_seconds=86_400,
        max_quantity=1,
        shipping_policy="free_shipping",
        shipping_bearer="seller",
        shipping_included=True,
        dispatch_policy="within_48h",
        after_sales_policy="standard_support",
        return_policy="quality_issue_only",
    )
    snapshot = public_sales_policy_snapshot({"version": 2, **policy.model_dump()})
    assert snapshot["policy_text"] == {
        "shipping_policy": "包邮",
        "shipping_bearer": "卖家承担运费",
        "dispatch_policy": "48小时内发货",
        "after_sales_policy": "支持标准售后",
        "return_policy": "仅质量问题支持退货",
    }


def test_buyer_fixed_shipping_is_public_text_without_exposing_raw_pricing_fields() -> None:
    snapshot = public_sales_policy_snapshot({
        "version": 9,
        "shipping_policy": "buyer_paid",
        "shipping_bearer": "buyer",
        "shipping_included": False,
        "fixed_shipping_fen": 1_200,
        "shipping_cost_fen": 9_900,
        "dispatch_policy": "within_24h",
        "after_sales_policy": "warranty_support",
        "return_policy": "quality_issue_only",
    })
    rendered = render_public_sales_policy_prompt(snapshot)

    assert snapshot["policy_text"]["fixed_shipping_fee"] == "固定运费12元"
    assert "fixed_shipping_fen" not in snapshot
    assert "shipping_cost_fen" not in snapshot
    assert "运费政策：运费由买家承担" in rendered
    assert "固定运费：12元" in rendered
    assert "运费承担：买家承担运费" not in rendered
    assert "24小时内发货" in rendered
    assert "支持质保售后" in rendered
    assert "仅质量问题支持退货" in rendered


@pytest.mark.parametrize("updates", [
    {"shipping_policy": "buyer_paid", "shipping_bearer": "seller"},
    {"shipping_policy": "free_shipping", "shipping_bearer": "seller", "shipping_included": False},
    {"shipping_policy": "seller_paid", "shipping_bearer": "seller", "shipping_included": True, "fixed_shipping_fen": 1_200},
])
def test_sales_policy_rejects_inconsistent_shipping_configuration(updates: dict) -> None:
    values = {
        "min_absolute_profit_fen": 0,
        "initial_target_margin_bps": 0,
        "counter_target_margin_bps": 0,
        "final_target_margin_bps": 0,
        "quote_ttl_seconds": 900,
        "price_freshness_seconds": 86_400,
        "max_quantity": 1,
        **updates,
    }
    with pytest.raises(ValueError, match="sales_shipping_policy_inconsistent"):
        PricingPolicyInput(**values)


def test_reply_group_is_one_canonical_turn_with_bounded_segments() -> None:
    group = normalize_reply_group(" 这款有现货；；这个价格我现在还拿不准；你要几支？ ", source_run_id=9)
    assert group.canonical_text == "这款有现货；这个价格我现在还拿不准；你要几支？"
    assert group.segments == ("这款有现货", "这个价格我现在还拿不准", "你要几支？")
    assert group.segment_count == 3
    assert group.source_run_id == 9

    sentence_split = normalize_reply_group(
        "这是第一句用于说明当前业务事实并保持自然客服语气，不做未经确认的承诺。"
        "这是第二句用于说明后续需要人工核实并在确认后回复买家。",
        source_run_id=10,
    )
    assert sentence_split.segment_count == 2
    assert "；" in sentence_split.canonical_text


@pytest.mark.parametrize("text", ["！！！", "a；b；c；d；e；f"])
def test_reply_group_rejects_unsafe_segment_shapes(text: str) -> None:
    with pytest.raises(ReplyGroupError):
        normalize_reply_group(text, source_run_id=1)


def test_reply_group_segment_length_hard_rule_blocks_over_forty_chars() -> None:
    with pytest.raises(ReplyGroupError, match="reply_segment_invalid"):
        normalize_reply_group("x" * 41, source_run_id=1)
    group = normalize_reply_group("x" * 40 + "\n" + "y" * 40, source_run_id=1)
    assert group.segment_count == 1


def test_history_merge_prefers_session_deduplicates_and_merges_reply_fragments() -> None:
    t0 = datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc)
    external = [
        ContextHistoryMessage(2, "buyer", "你好", t0, "external", external_message_id="m1"),
        ContextHistoryMessage(2, "assistant", "第一段", t0 + timedelta(seconds=1), "external", external_message_id="m2", reply_group_id="g1"),
        ContextHistoryMessage(2, "assistant", "第二段", t0 + timedelta(seconds=2), "external", external_message_id="m3", reply_group_id="g1"),
    ]
    session = [
        ContextHistoryMessage(2, "buyer", "你好", t0, "session", external_message_id="m1"),
        ContextHistoryMessage(2, "assistant", "第一段；第二段", t0 + timedelta(seconds=2), "session", external_message_id="canonical-g1", reply_group_id="g1"),
    ]
    result = merge_context_history(owner_id=2, external_history=external, session_history=session, max_messages=12)
    assert [(m.role, m.content) for m in result.messages] == [("buyer", "你好"), ("assistant", "第一段；第二段")]
    assert result.deduplicated_count == 3
    assert result.reply_group_count == 1
    assert result.truncated is False


def test_history_merge_hash_fallback_owner_isolation_and_truncation() -> None:
    now = datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc)
    duplicate = ContextHistoryMessage(2, "buyer", "  同一 内容 ", now, "external")
    session = ContextHistoryMessage(2, "buyer", "同一 内容", now, "session")
    result = merge_context_history(owner_id=2, external_history=[duplicate], session_history=[session], max_messages=1)
    assert len(result.messages) == 1
    assert result.deduplicated_count == 1
    with pytest.raises(ValueError, match="owner_scope_mismatch"):
        merge_context_history(owner_id=2, external_history=[ContextHistoryMessage(3, "buyer", "x", now, "external")], session_history=[])


def test_history_merge_exact_text_uses_inclusive_ten_second_window() -> None:
    now = datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc)
    external = [
        ContextHistoryMessage(2, "assistant", "已核实，可以发货", now, "canonical", external_message_id="remote-1"),
        ContextHistoryMessage(2, "assistant", "超过窗口应保留", now, "canonical", external_message_id="remote-2"),
    ]
    session = [
        ContextHistoryMessage(2, "assistant", " 已核实，可以发货 ", now + timedelta(seconds=10), "debug_session", external_message_id="debug-1"),
        ContextHistoryMessage(2, "assistant", "超过窗口应保留", now + timedelta(seconds=11), "debug_session", external_message_id="debug-2"),
    ]
    result = merge_context_history(owner_id=2, external_history=external, session_history=session)
    assert result.deduplicated_count == 1
    assert [row.content.strip() for row in result.messages] == ["超过窗口应保留", "已核实，可以发货", "超过窗口应保留"]


def test_cache_stable_prefix_hash_ignores_dynamic_history() -> None:
    prefix = ["platform-v1", "business-v3", "sales-v4", "safety-v2", "tools-v7"]
    assert stable_prefix_hash(prefix) == stable_prefix_hash(list(prefix))
    assert stable_prefix_hash(prefix) != stable_prefix_hash(prefix + ["buyer question"])


def test_category_semantics_uses_compact_path_and_complete_name() -> None:
    semantics = derive_category_semantics(
        display_name="BABOLAT PURE AERO 2026 网球拍",
        matched_category_path_compact=["BABOLAT百保力", "babolat网球拍"],
    )
    assert semantics.display_name == "BABOLAT PURE AERO 2026 网球拍"
    assert semantics.category_path == "BABOLAT百保力 / babolat网球拍"
    assert semantics.primary_category == "BABOLAT百保力"
    assert semantics.secondary_category == "babolat网球拍"


def test_admin_product_catalog_accepts_fixed_twenty_item_page() -> None:
    value = ProductSearchInput(query="", limit=20, offset=40)
    assert value.limit == 20
    assert value.offset == 40


def test_health_matrix_has_exact_bucket_contracts() -> None:
    assert AgentObservabilityService._range_definition("24h") == (24, timedelta(hours=1))
    assert AgentObservabilityService._range_definition("7d") == (21, timedelta(hours=8))
    assert AgentObservabilityService._range_definition("30d") == (30, timedelta(days=1))


def test_health_bucket_reports_cache_p95_and_tool_results() -> None:
    start = datetime(2026, 7, 15, tzinfo=timezone.utc)
    end = start + timedelta(hours=1)
    providers = [
        SimpleNamespace(success=True, latency_ms=100, prompt_tokens=100, completion_tokens=20, cached_prompt_tokens=40, total_tokens=120, finished_at=end),
        SimpleNamespace(success=False, latency_ms=300, prompt_tokens=0, completion_tokens=0, cached_prompt_tokens=0, total_tokens=0, finished_at=end),
    ]
    runs = [
        SimpleNamespace(status="generated", total_duration_ms=100, completed_at=end, finished_at=end),
        SimpleNamespace(status="validation_failed", total_duration_ms=900, completed_at=end, finished_at=end),
    ]
    tools = [
        SimpleNamespace(id=21, success=True, latency_ms=40, tool_name="product.search_products", result_summary_json={"result_count": 3}, created_at=end),
        SimpleNamespace(id=22, success=False, latency_ms=60, tool_name="product.search_products", result_summary_json={}, created_at=end),
    ]
    actual_tool_time = end - timedelta(minutes=5)
    bucket = AgentObservabilityService._metric_bucket(
        start,
        end,
        providers,
        runs,
        tools,
        {21: actual_tool_time, 22: actual_tool_time},
    )
    assert bucket.agent_success_rate == 0.5
    assert bucket.agent_p95_latency_ms == 900
    assert bucket.provider_p95_latency_ms == 300
    assert bucket.tool_p95_latency_ms == 60
    assert bucket.agent_last_completed_at == end
    assert bucket.provider_last_completed_at == end
    assert bucket.tool_last_completed_at == actual_tool_time
    assert bucket.cache_rate == 0.4
    assert bucket.tool_result_count == 3
    assert bucket.tool_name_summary == {"product.search_products": 2}

from datetime import datetime, timedelta, timezone

import pytest

from common.agent.pricing import (
    PriceIntentDetector,
    PricingError,
    QuoteBoundOutputValidator,
    PublicQuoteDTO,
    hard_floor_fen,
    minimum_sale_price_fen,
    required_profit_fen,
    margin_floor_fen,
    parse_fen,
    target_price_fen,
)
from common.services.product_source_router import validate_protected_price_mapping


def test_gross_margin_math_uses_integer_ceiling_and_absolute_profit_floor():
    assert margin_floor_fen(10_000, 1_000) == 11_112
    assert hard_floor_fen(10_000, 1_000, 1_500) == 11_500
    assert target_price_fen(10_000, 1_500) == 11_765


def test_documented_profit_and_shipping_formula_uses_integer_fen():
    assert required_profit_fen(10_001, 1_000, 500) == 1_001
    assert minimum_sale_price_fen(10_001, 1_000, 500, 800) == 11_802


@pytest.mark.parametrize("value", [0, -1, 1.2, True, "1.001"])
def test_cost_is_positive_and_float_free(value):
    with pytest.raises(PricingError):
        parse_fen(value)


def test_large_integer_is_safe():
    assert hard_floor_fen(10**18, 9999, 10**18) > 10**18


@pytest.mark.parametrize("text", ["多少钱", "最低多少", "能便宜吗", "还能便宜点吗", "20元", "￥20", "一分钱", "按成本卖"])
def test_price_intent_is_backend_owned(text):
    assert PriceIntentDetector.detect(text)


@pytest.mark.parametrize("text", ["V3", "100L", "2025款", "16×19"])
def test_product_model_numbers_are_not_price_intent(text):
    assert not PriceIntentDetector.detect(text)


def _quote(price=2000, *, expires=None):
    return PublicQuoteDTO(quote_id="q_opaque", approved_price_fen=price, currency="CNY", decision="approved", expires_at=expires or datetime.now(timezone.utc) + timedelta(minutes=5), public_reason_code="approved")


def test_output_requires_quote_and_exact_amount():
    with pytest.raises(PricingError, match="quote_required"):
        QuoteBoundOutputValidator.validate("这款多少钱？", price_intent=True, quote=None)
    assert QuoteBoundOutputValidator.validate("可以，20元。", price_intent=True, quote=_quote()) == "可以，20元。"
    with pytest.raises(PricingError, match="quote_amount_mismatch"):
        QuoteBoundOutputValidator.validate("可以，19元。", price_intent=True, quote=_quote())


@pytest.mark.parametrize("text", [
    "价格需要进一步确认。",
    "这款价格需要人工确认，我确认后再回复您。",
])
def test_unconfigured_pricing_allows_only_amount_free_manual_deferral(text):
    assert QuoteBoundOutputValidator.validate(text, price_intent=True, quote=None) == text

    with pytest.raises(PricingError, match="quote_required"):
        QuoteBoundOutputValidator.validate("我稍后再看看。", price_intent=True, quote=None)


@pytest.mark.parametrize("text", ["20元到30元", "约20元，也可以21元", "2 0元", "￥20和20元"])
def test_ambiguous_or_multiple_amounts_fail_closed(text):
    with pytest.raises(PricingError):
        QuoteBoundOutputValidator.validate(text, price_intent=True, quote=_quote())


def test_expired_quote_is_rejected():
    with pytest.raises(PricingError, match="quote_expired"):
        QuoteBoundOutputValidator.validate("20元", price_intent=True, quote=_quote(expires=datetime.now(timezone.utc) - timedelta(seconds=1)))


def test_protected_mapping_has_fixed_internal_targets_only():
    assert validate_protected_price_mapping({"cost_price": "internal.cost_fen"}) == {"cost_price": "internal.cost_fen"}
    with pytest.raises(Exception):
        validate_protected_price_mapping({"hard_floor": "private.floor"})

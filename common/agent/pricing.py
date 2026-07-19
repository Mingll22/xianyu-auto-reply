"""Deterministic, server-side pricing policy and quote safety boundaries.

This module deliberately separates private pricing inputs from the public quote
contract.  All monetary values are integer fen and all margins are basis points.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from typing import Any, Awaitable, Callable, Iterable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from common.models import (
    AgentProductSource,
    AgentRun,
    AgentUserSettings,
    PricingProductOverride,
    PricingPolicySettings,
    PricingQuoteDecision,
)


PRICING_ERROR_CODES = (
    "pricing_not_configured", "pricing_source_missing", "pricing_source_stale",
    "pricing_policy_invalid", "pricing_source_invalid", "quote_required",
    "quote_expired", "quote_superseded", "quote_scope_mismatch",
    "quote_amount_mismatch", "price_expression_unsupported", "price_manual_review_required",
    "draft_price_invalid",
)
_MARGIN_FIELDS = ("min_gross_margin_bps", "initial_target_margin_bps", "counter_target_margin_bps", "final_target_margin_bps")
_CURRENCY = "CNY"


class PricingError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def ceil_div(numerator: int, denominator: int) -> int:
    if numerator < 0 or denominator <= 0:
        raise PricingError("pricing_policy_invalid")
    return (numerator + denominator - 1) // denominator


def parse_fen(value: Any) -> int:
    """Parse a non-negative integer fen amount without accepting float math."""
    if isinstance(value, bool) or value is None:
        raise PricingError("pricing_source_invalid")
    if isinstance(value, int):
        result = value
    elif isinstance(value, Decimal):
        scaled = (value * 100).quantize(Decimal("1"), rounding=ROUND_CEILING)
        if value < 0 or scaled != value * 100:
            raise PricingError("pricing_source_invalid")
        result = int(scaled)
    elif isinstance(value, str):
        raw = value.strip().replace(",", "")
        if not re.fullmatch(r"\d+(?:\.\d{1,2})?", raw):
            raise PricingError("pricing_source_invalid")
        try:
            amount = Decimal(raw)
        except InvalidOperation as exc:
            raise PricingError("pricing_source_invalid") from exc
        result = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_CEILING))
    else:
        raise PricingError("pricing_source_invalid")
    if result <= 0:
        raise PricingError("pricing_source_invalid")
    return result


PROTECTED_COST_FIELDS = ("recprice", "costprice", "dprecprice", "preprice")


def aggregate_cost_basis_fen(raw: dict[str, Any], selected_fields: Iterable[str]) -> int:
    """Resolve a private max-positive cost basis from approved raw field names.

    The selected name and individual values must stay inside the pricing
    repository. Only the aggregate integer-fen value may reach the engine.
    """
    fields = tuple(selected_fields)
    if not fields or any(field not in PROTECTED_COST_FIELDS for field in fields):
        raise PricingError("pricing_policy_invalid")
    values: list[int] = []
    for field in fields:
        try:
            values.append(parse_fen(raw.get(field)))
        except PricingError:
            continue
    if not values:
        raise PricingError("pricing_source_invalid")
    return max(values)


def validate_margin_bps(value: Any, *, allow_zero: bool = True) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PricingError("pricing_policy_invalid")
    if value < (0 if allow_zero else 1) or value >= 10_000:
        raise PricingError("pricing_policy_invalid")
    return value


def margin_floor_fen(cost_fen: int, min_gross_margin_bps: int) -> int:
    if cost_fen <= 0:
        raise PricingError("pricing_source_invalid")
    validate_margin_bps(min_gross_margin_bps)
    return ceil_div(cost_fen * 10_000, 10_000 - min_gross_margin_bps)


def hard_floor_fen(cost_fen: int, min_gross_margin_bps: int, min_absolute_profit_fen: int) -> int:
    if min_absolute_profit_fen < 0 or cost_fen <= 0:
        raise PricingError("pricing_source_invalid")
    return max(margin_floor_fen(cost_fen, min_gross_margin_bps), cost_fen + min_absolute_profit_fen)


def required_profit_fen(cost_fen: int, minimum_profit_rate_bps: int, minimum_absolute_profit_fen: int) -> int:
    """Required profit using the documented markup formula, never float math."""
    if cost_fen <= 0 or minimum_absolute_profit_fen < 0:
        raise PricingError("pricing_source_invalid")
    rate = validate_margin_bps(minimum_profit_rate_bps)
    return max(ceil_div(cost_fen * rate, 10_000), minimum_absolute_profit_fen)


def minimum_sale_price_fen(cost_fen: int, minimum_profit_rate_bps: int, minimum_absolute_profit_fen: int, shipping_cost_fen: int) -> int:
    if shipping_cost_fen < 0:
        raise PricingError("pricing_policy_invalid")
    return cost_fen + required_profit_fen(cost_fen, minimum_profit_rate_bps, minimum_absolute_profit_fen) + shipping_cost_fen


def markup_target_price_fen(cost_fen: int, target_profit_rate_bps: int, shipping_cost_fen: int) -> int:
    if cost_fen <= 0 or shipping_cost_fen < 0:
        raise PricingError("pricing_source_invalid")
    return cost_fen + ceil_div(cost_fen * validate_margin_bps(target_profit_rate_bps), 10_000) + shipping_cost_fen


def target_price_fen(cost_fen: int, target_margin_bps: int) -> int:
    if cost_fen <= 0:
        raise PricingError("pricing_source_invalid")
    return margin_floor_fen(cost_fen, validate_margin_bps(target_margin_bps))


def validate_policy_values(policy: Any) -> None:
    from common.agent.policies import validate_public_fulfillment_policy

    try:
        validate_public_fulfillment_policy(policy)
    except ValueError as exc:
        raise PricingError("pricing_policy_invalid") from exc
    if str(policy.currency) != _CURRENCY:
        raise PricingError("pricing_policy_invalid")
    if not 1 <= int(policy.quote_ttl_seconds) <= 86_400 or not 1 <= int(policy.price_freshness_seconds) <= 31_536_000 or int(policy.max_quantity) < 1:
        raise PricingError("pricing_policy_invalid")
    basis_mode = str(getattr(policy, "pricing_basis_mode", "legacy_gross_margin_v1"))
    if basis_mode != "cost_markup_v1":
        if bool(policy.enabled):
            raise PricingError("pricing_policy_invalid")
        return
    selected_fields = tuple(getattr(policy, "selected_cost_fields_json", None) or ())
    if not selected_fields or len(set(selected_fields)) != len(selected_fields) or any(field not in PROTECTED_COST_FIELDS for field in selected_fields):
        raise PricingError("pricing_policy_invalid")
    if str(getattr(policy, "cost_aggregation_rule", "")) != "max_positive":
        raise PricingError("pricing_policy_invalid")
    required = (
        getattr(policy, "cost_mapping_name", None),
        getattr(policy, "minimum_profit_rate_bps", None),
        getattr(policy, "target_profit_rate_min_bps", None),
        getattr(policy, "target_profit_rate_max_bps", None),
        getattr(policy, "shipping_cost_fen", None),
    )
    if not bool(policy.enabled) and any(value is None or value == "" for value in required):
        return
    if any(value is None or value == "" for value in required):
        raise PricingError("pricing_policy_invalid")
    minimum = validate_margin_bps(int(policy.minimum_profit_rate_bps))
    range_min = validate_margin_bps(int(policy.target_profit_rate_min_bps))
    range_max = validate_margin_bps(int(policy.target_profit_rate_max_bps))
    targets = [
        validate_margin_bps(int(getattr(policy, field)))
        for field in ("initial_markup_bps", "counter_markup_bps", "final_markup_bps")
    ]
    if not (range_max >= targets[0] >= targets[1] >= range_min >= targets[2] >= minimum):
        raise PricingError("pricing_policy_invalid")
    if int(policy.min_absolute_profit_fen) < 0 or not 1 <= int(policy.quote_ttl_seconds) <= 86_400:
        raise PricingError("pricing_policy_invalid")
    if int(policy.shipping_cost_fen) < 0:
        raise PricingError("pricing_policy_invalid")
    if int(getattr(policy, "max_auto_negotiation_rounds", 0)) not in range(0, 11):
        raise PricingError("pricing_policy_invalid")
    if str(getattr(policy, "below_floor_action", "")) not in {"reject", "manual_review"}:
        raise PricingError("pricing_policy_invalid")
    if str(getattr(policy, "invalid_price_action", "")) != "manual_review":
        raise PricingError("pricing_policy_invalid")


def policy_snapshot_hash(policy: Any, override: Any | None = None) -> str:
    public = {"policy_version": int(policy.version), "override_version": int(override.version) if override else None}
    return hashlib.sha256(json.dumps(public, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class PublicQuoteDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quote_id: str = Field(description="服务端生成的公开 Quote ID")
    approved_price_fen: int | None = Field(description="允许对买家展示的整数分报价；人工确认时为空")
    currency: str = Field(default=_CURRENCY, description="公开报价币种")
    decision: str = Field(description="公开决策：批准、拒绝或人工确认")
    expires_at: datetime = Field(description="Quote 失效时间")
    public_reason_code: str = Field(description="不泄漏内部计算的公开原因码")


@dataclass(frozen=True)
class QuoteScope:
    platform_user_id: int
    conversation_id: int | None
    debug_session_id: str | None
    run_id: int | None
    product_id: str
    quantity: int
    policy_version: int
    policy_snapshot_hash: str
    source_id: int
    source_version: int


def _freshness_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


class PriceIntentDetector:
    _TERMS = re.compile(r"多少钱|什么价格|报价|最低多少|(?:还)?能?便宜(?:点|些|一点|吗)?|优惠|打折|砍价|包邮多少钱|总价|单价|按成本卖|一分钱|成本价", re.I)
    _AMOUNT = re.compile(r"(?:¥|￥|\d+(?:[.,]\d{1,2})?\s*(?:元|块钱?|人民币)|一分钱)", re.I)
    _MODEL = re.compile(r"^(?:v?\d+[a-z]{0,3}|\d{4}款|\d+[lL]|\d+[×x*]\d+)$", re.I)

    @classmethod
    def detect(cls, text: str) -> bool:
        value = str(text or "")
        if cls._TERMS.search(value) or cls._AMOUNT.search(value):
            return True
        # Bare numbers are not price intent when they are clearly model/spec data.
        tokens = re.findall(r"(?<![A-Za-z])\d+(?:\.\d+)?[A-Za-z×x*]?", value)
        return any(not cls._MODEL.fullmatch(token) for token in tokens) and False


_QUANTITY_PATTERN = re.compile(
    r"(?:买|要|拿|来|订|购买|想买)?\s*(\d{1,3}|[一二两三四五六七八九十]{1,3})\s*(?:支|件|个|把|套|盒|份)",
    re.I,
)


def requested_quantity(text: str, *, default: int = 1) -> int:
    """Extract an explicitly requested merchandise quantity, without treating model numbers as quantities."""
    match = _QUANTITY_PATTERN.search(str(text or ""))
    if not match:
        return default
    raw = match.group(1)
    if raw.isdigit():
        return max(1, int(raw))
    digits = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    if raw == "十":
        return 10
    if "十" in raw:
        tens, ones = raw.split("十", 1)
        return (digits.get(tens, 1) * 10) + digits.get(ones, 0)
    return digits.get(raw, default)


def _chinese_amount_to_fen(text: str) -> int | None:
    if "一分钱" in text:
        return 1
    return None


def extract_price_amounts(text: str) -> list[int]:
    value = str(text or "")
    amounts: list[int] = []
    chinese = _chinese_amount_to_fen(value)
    if chinese is not None:
        amounts.append(chinese)
    for match in re.finditer(r"(?:¥|￥)\s*(\d+(?:\.\d{1,2})?)|(?<![A-Za-z])([0-9][0-9,]*(?:\.\d{1,2})?)\s*(?:元|块钱?|人民币)", value, re.I):
        raw = next(group for group in match.groups() if group is not None).replace(",", "")
        try:
            amount = Decimal(raw)
            amounts.append(int((amount * 100).quantize(Decimal("1"), rounding=ROUND_CEILING)))
        except InvalidOperation as exc:
            raise PricingError("price_expression_unsupported") from exc
    if re.search(r"(?:¥|￥|元|块|人民币)\s*\d|\d\s+\d\s*(?:元|块)", value):
        raise PricingError("price_expression_unsupported")
    if re.search(r"\d+(?:\.\d+)?\s*(?:-|~|～|至|到)\s*(?:¥|￥)?\s*\d", value):
        raise PricingError("price_expression_unsupported")
    return amounts


class QuoteBoundOutputValidator:
    """Deterministically validates public text against one current Quote DTO."""

    @classmethod
    def validate(
        cls,
        text: str,
        *,
        price_intent: bool,
        quote: PublicQuoteDTO | dict[str, Any] | None,
        allow_reviewed_price_policy: bool = False,
        now: datetime | None = None,
    ) -> str:
        amounts = extract_price_amounts(text)
        if not amounts:
            decision = (
                quote.decision
                if isinstance(quote, PublicQuoteDTO)
                else str(quote.get("decision") or "")
                if isinstance(quote, dict)
                else ""
            )
            approved_price_fen = (
                quote.approved_price_fen
                if isinstance(quote, PublicQuoteDTO)
                else quote.get("approved_price_fen")
                if isinstance(quote, dict)
                else None
            )
            quote_has_public_amount = bool(
                decision in {"approved", "counter"}
                and approved_price_fen is not None
            )
            if price_intent and quote_has_public_amount:
                raise PricingError("quote_amount_missing")
            if price_intent and not quote_has_public_amount:
                safe_deferral = any(phrase in text for phrase in (
                    "价格需要进一步确认",
                    "价格需要确认",
                    "价格需进一步确认",
                    "价格需人工确认",
                    "价格需要人工确认",
                    "价格这边需要再确认一下",
                ))
                reviewed_policy_reply = bool(
                    allow_reviewed_price_policy
                    and re.search(
                        r"(?:当前|目前|这款|该商品)?(?:标价|价格)?(?:暂不|暂时不|目前不)"
                        r"(?:支持)?(?:直接)?(?:降价|优惠|议价|还价|改价|降低)",
                        text,
                    )
                )
                if not safe_deferral and not reviewed_policy_reply:
                    raise PricingError("quote_required")
            return text
        if len(amounts) != 1 or quote is None:
            raise PricingError("price_manual_review_required" if quote is not None else "quote_required")
        public = quote if isinstance(quote, PublicQuoteDTO) else PublicQuoteDTO.model_validate(quote)
        check_time = now or datetime.now(timezone.utc)
        expires = public.expires_at if public.expires_at.tzinfo else public.expires_at.replace(tzinfo=timezone.utc)
        if public.decision not in {"approved", "counter"} or public.approved_price_fen is None:
            raise PricingError("quote_required")
        if expires <= check_time:
            raise PricingError("quote_expired")
        if amounts[0] != public.approved_price_fen:
            raise PricingError("quote_amount_mismatch")
        return text


def public_quote_reply(question: str, quote: PublicQuoteDTO | dict[str, Any]) -> str:
    """Render the one exact public amount already approved by the Quote DTO."""
    public = quote if isinstance(quote, PublicQuoteDTO) else PublicQuoteDTO.model_validate(quote)
    if public.decision not in {"approved", "counter"} or public.approved_price_fen is None:
        raise PricingError("quote_required")
    amount = (Decimal(public.approved_price_fen) / Decimal(100)).quantize(Decimal("0.01"))
    amount_text = format(amount, "f").rstrip("0").rstrip(".")
    quantity = requested_quantity(question)
    unit = next((candidate for candidate in ("支", "件", "个", "把", "套", "盒", "份") if candidate in str(question or "")), "件")
    numeral = {1: "一", 2: "两", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九", 10: "十"}.get(quantity, str(quantity))
    return f"{numeral}{unit}一共{amount_text}元" if quantity > 1 else f"这款当前可给到{amount_text}元"


class PricingPolicyEngine:
    """The only server-side entry point that can create an externally usable quote."""

    def __init__(self, session: AsyncSession, *, price_resolver: Callable[..., Awaitable[dict[str, Any]]] | None = None):
        self.session = session
        self.price_resolver = price_resolver

    async def _policy(self, platform_user_id: int) -> PricingPolicySettings:
        policy = (await self.session.execute(select(PricingPolicySettings).where(PricingPolicySettings.platform_user_id == platform_user_id))).scalar_one_or_none()
        if policy is None:
            raise PricingError("pricing_not_configured")
        validate_policy_values(policy)
        if not policy.enabled:
            raise PricingError("pricing_not_configured")
        return policy

    async def _source(self, platform_user_id: int) -> AgentProductSource:
        setting = (await self.session.execute(select(AgentUserSettings).where(AgentUserSettings.platform_user_id == platform_user_id))).scalar_one_or_none()
        source_id = getattr(setting, "active_product_source_id", None) if setting else None
        source = (await self.session.execute(select(AgentProductSource).where(AgentProductSource.id == source_id, AgentProductSource.platform_user_id == platform_user_id, AgentProductSource.enabled.is_(True)))).scalar_one_or_none()
        if source is None:
            raise PricingError("pricing_source_missing")
        return source

    async def quote(
        self, *, platform_user_id: int, conversation_id: int | None, debug_session_id: str | None,
        run_id: int | None, product_id: str, quantity: int, negotiation_stage: str,
        buyer_offer_fen: int | None, grounded_product_ids: Iterable[str], source: AgentProductSource | None = None,
        price_context: dict[str, Any] | None = None, now: datetime | None = None,
    ) -> PublicQuoteDTO:
        if product_id not in {str(value) for value in grounded_product_ids}:
            raise PricingError("quote_scope_mismatch")
        if quantity < 1:
            raise PricingError("pricing_policy_invalid")
        if negotiation_stage not in {"initial", "counter", "final"}:
            raise PricingError("pricing_policy_invalid")
        policy = await self._policy(platform_user_id)
        source = source or await self._source(platform_user_id)
        if not source.enabled:
            raise PricingError("pricing_source_missing")
        price_context = price_context or {}
        invalid_price_source = False
        if self.price_resolver:
            try:
                price_context = await self.price_resolver(source=source, product_id=product_id)
            except PricingError:
                price_context = {}
                invalid_price_source = True
        try:
            cost_fen = parse_fen(price_context.get("cost_basis_fen", price_context.get("cost_price_fen", price_context.get("cost_price"))))
        except PricingError:
            cost_fen = None
            invalid_price_source = True
        freshness = _freshness_datetime(price_context.get("freshness_at"))
        current = now or datetime.now(timezone.utc)
        if freshness is None or freshness < current - timedelta(seconds=int(policy.price_freshness_seconds)):
            invalid_price_source = True
        override = (await self.session.execute(select(PricingProductOverride).where(PricingProductOverride.platform_user_id == platform_user_id, PricingProductOverride.product_id == product_id, PricingProductOverride.enabled.is_(True)))).scalar_one_or_none()
        if override and override.expires_at and (override.expires_at.replace(tzinfo=timezone.utc) if override.expires_at.tzinfo is None else override.expires_at) <= current:
            override = None
        offer = buyer_offer_fen
        if offer is not None and (isinstance(offer, bool) or not isinstance(offer, int) or offer < 0):
            raise PricingError("pricing_policy_invalid")
        hard_floor: int | None = None
        target: int | None = None
        if invalid_price_source or cost_fen is None:
            decision, approved = "manual_review", None
        else:
            total_cost_fen = cost_fen * quantity
            effective_min = int(policy.minimum_profit_rate_bps)
            effective_abs = int(override.min_absolute_profit_fen) if override and override.min_absolute_profit_fen is not None else int(policy.min_absolute_profit_fen)
            shipping_cost = int(policy.shipping_cost_fen)
            hard_floor = minimum_sale_price_fen(total_cost_fen, effective_min, effective_abs, shipping_cost)
            target_field = {"initial": "initial_markup_bps", "counter": "counter_markup_bps", "final": "final_markup_bps"}[negotiation_stage]
            target_margin = int(getattr(override, target_field)) if override and getattr(override, target_field) is not None else int(getattr(policy, target_field))
            target = max(hard_floor, markup_target_price_fen(total_cost_fen, target_margin, shipping_cost))
            decision, approved = "counter", target
            if negotiation_stage == "final" and offer is not None:
                if offer >= target:
                    decision, approved = "approved", offer
                else:
                    decision, approved = "reject", None
            elif offer is not None and offer >= target:
                decision, approved = "approved", offer
            elif offer is not None and offer < hard_floor:
                action = str(getattr(policy, "below_floor_action", "manual_review"))
                decision, approved = ("reject", None) if action == "reject" else ("manual_review", None)
        expires = current + timedelta(seconds=int(policy.quote_ttl_seconds))
        quote_id = "q_" + secrets.token_urlsafe(24)
        snapshot_hash = policy_snapshot_hash(policy, override)
        source_hash = hashlib.sha256(json.dumps({"id": source.id, "version": source.version}, sort_keys=True).encode()).hexdigest()
        scope_filter = [PricingQuoteDecision.platform_user_id == platform_user_id, PricingQuoteDecision.product_id == product_id, PricingQuoteDecision.quantity == quantity, PricingQuoteDecision.status == "active"]
        if debug_session_id is not None:
            scope_filter.append(PricingQuoteDecision.debug_session_id == debug_session_id)
        else:
            scope_filter.append(PricingQuoteDecision.conversation_id == conversation_id)
        await self.session.execute(update(PricingQuoteDecision).where(*scope_filter).values(status="superseded", superseded_at=current))
        row = PricingQuoteDecision(
            quote_id=quote_id, platform_user_id=platform_user_id, conversation_id=conversation_id,
            debug_session_id=debug_session_id, run_id=run_id, product_id=product_id, quantity=quantity,
            negotiation_stage=negotiation_stage, buyer_offer_fen=offer, approved_price_fen=approved,
            currency=_CURRENCY, decision=decision, public_reason_code="approved" if decision == "approved" else "price_requires_confirmation" if decision == "manual_review" else "rejected" if decision == "reject" else "counter_offer",
            policy_version=policy.version, policy_snapshot_hash=snapshot_hash, product_source_id=source.id,
            product_source_version=source.version, product_price_freshness_at=freshness, quote_expires_at=expires,
            status="active", private_cost_fen=(cost_fen * quantity if cost_fen is not None else None), private_hard_floor_fen=hard_floor, private_target_fen=target,
            private_snapshot_json={"source_hash": source_hash, "override_version": override.version if override else None},
        )
        self.session.add(row)
        await self.session.flush()
        return PublicQuoteDTO(quote_id=quote_id, approved_price_fen=approved, currency=_CURRENCY, decision=decision, expires_at=expires, public_reason_code=row.public_reason_code)


async def validate_quote_row(session: AsyncSession, quote_id: str, *, owner_id: int, conversation_id: int | None, debug_session_id: str | None, product_id: str, quantity: int, policy_version: int | None = None, source_version: int | None = None, now: datetime | None = None) -> PricingQuoteDecision:
    quote = (await session.execute(select(PricingQuoteDecision).where(PricingQuoteDecision.quote_id == quote_id, PricingQuoteDecision.platform_user_id == owner_id))).scalar_one_or_none()
    if quote is None:
        raise PricingError("quote_scope_mismatch")
    if quote.conversation_id != conversation_id or quote.debug_session_id != debug_session_id or quote.product_id != product_id or quote.quantity != quantity:
        raise PricingError("quote_scope_mismatch")
    if policy_version is not None and quote.policy_version != policy_version:
        raise PricingError("quote_superseded")
    if source_version is not None and quote.product_source_version != source_version:
        raise PricingError("quote_superseded")
    check_time = now or datetime.now(timezone.utc)
    expiry = quote.quote_expires_at.replace(tzinfo=timezone.utc) if quote.quote_expires_at.tzinfo is None else quote.quote_expires_at
    if quote.status == "expired" or expiry <= check_time:
        quote.status = "expired"
        raise PricingError("quote_expired")
    if quote.status == "superseded":
        raise PricingError("quote_superseded")
    return quote


async def draft_price_validation(session: AsyncSession, *, content: str, quote_id: str | None, owner_id: int, conversation_id: int, now: datetime | None = None) -> str:
    """Return valid/non_price/invalid without preventing a human edit save."""
    intent = PriceIntentDetector.detect(content)
    if not quote_id:
        try:
            amounts = extract_price_amounts(content)
        except PricingError:
            return "invalid"
        if intent or amounts:
            return "invalid"
        return "non_price"
    quote = (await session.execute(select(PricingQuoteDecision).where(PricingQuoteDecision.quote_id == quote_id, PricingQuoteDecision.platform_user_id == owner_id, PricingQuoteDecision.conversation_id == conversation_id))).scalar_one_or_none()
    if quote is None:
        return "invalid"
    policy = (await session.execute(select(PricingPolicySettings).where(PricingPolicySettings.platform_user_id == owner_id))).scalar_one_or_none()
    setting = (await session.execute(select(AgentUserSettings).where(AgentUserSettings.platform_user_id == owner_id))).scalar_one_or_none()
    source_version = None
    if setting and setting.active_product_source_id:
        source_version = (await session.execute(select(AgentProductSource.version).where(AgentProductSource.id == setting.active_product_source_id, AgentProductSource.platform_user_id == owner_id))).scalar_one_or_none()
    if policy is None or policy.version != quote.policy_version or source_version != quote.product_source_version:
        return "invalid"
    public = PublicQuoteDTO(quote_id=quote.quote_id, approved_price_fen=quote.approved_price_fen, currency=quote.currency, decision=quote.decision, expires_at=quote.quote_expires_at, public_reason_code=quote.public_reason_code)
    try:
        QuoteBoundOutputValidator.validate(content, price_intent=intent, quote=public, now=now)
        return "valid" if extract_price_amounts(content) else "non_price"
    except PricingError:
        return "invalid"

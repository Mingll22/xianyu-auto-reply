from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from fastapi import FastAPI

from app.api.routes._exports import api_router
from app.api.routes.conversation_sync import _diagnostic
from common.services.conversation_sync import (
    RemoteMessage,
    can_manually_correct_message_origin,
    default_remote_origin,
    normalize_message_content,
    normalized_content_hash,
    plan_sync_window,
    remote_identity_key,
)
from common.services.reply_policy_mining import (
    ExtractedCandidate,
    candidate_dedup_key,
    decode_candidate_rows,
    human_edit_delta,
    infer_policy_intent,
    is_safe_policy_sample,
    substantial_human_edit,
)
from common.services.reply_policy_mining import ReplyPolicyError
from common.agent.runtime import answer_needs_human_review, unanswered_failure_stage
from common.models import AgentUnansweredReview, ConversationSyncCursor, ConversationSyncRun


def message(**overrides) -> RemoteMessage:
    values = {
        "platform_conversation_id": "c-1",
        "platform_message_id": "m-1",
        "client_message_id": None,
        "sender_platform_id": "seller-1",
        "sender_role": "seller",
        "direction": "outbound",
        "message_type": "text",
        "content": "  你好\n可以发货  ",
        "created_at": datetime(2026, 7, 16, 10, 0, 0),
    }
    values.update(overrides)
    return RemoteMessage(**values)


def test_remote_identity_and_content_normalization_are_stable():
    remote = message()
    assert remote_identity_key(remote) == ("id:m-1", "high")
    assert normalize_message_content(remote.content) == "你好 可以发货"
    assert normalized_content_hash(" 你好\n可以发货") == normalized_content_hash("你好 可以发货")
    fallback, confidence = remote_identity_key(message(platform_message_id=None))
    assert fallback.startswith("fallback:") and confidence == "low"


def test_sync_windows_are_full_then_day_bounded_and_resumable():
    started = datetime(2026, 7, 22, 12, 0, 0)
    cursor = SimpleNamespace(
        remote_cursor=None,
        backfill_completed=False,
        active_window_start_at=None,
        active_window_end_at=None,
    )
    initial = plan_sync_window(cursor, started_at=started, lookback_days=1)
    assert (initial.mode, initial.start_at, initial.end_at) == (
        "initial_backfill", None, started,
    )

    cursor.backfill_completed = True
    incremental = plan_sync_window(cursor, started_at=started, lookback_days=1)
    assert incremental.mode == "incremental_day"
    assert incremental.start_at == datetime(2026, 7, 21, 12, 0, 0)
    assert incremental.end_at == started

    cursor.remote_cursor = "next-page"
    cursor.active_window_start_at = incremental.start_at
    cursor.active_window_end_at = incremental.end_at
    resumed = plan_sync_window(cursor, started_at=datetime(2026, 7, 23), lookback_days=1)
    assert resumed.mode == "resume_window"
    assert resumed.resume_cursor == "next-page"
    assert resumed.start_at == incremental.start_at
    assert resumed.end_at == incremental.end_at


def test_unknown_seller_is_never_forced_to_human():
    origin = default_remote_origin(message(), "high")
    assert origin == {
        "content_origin": "imported_unknown",
        "dispatch_origin": "external_unknown",
        "reply_type": "probable_human",
        "origin_confidence": "low",
    }
    missing_id = default_remote_origin(message(platform_message_id=None), "low")
    assert missing_id["reply_type"] == "unknown"


def test_manual_origin_review_is_limited_to_unresolved_low_confidence_seller_messages():
    unresolved = SimpleNamespace(
        sender_role="seller",
        is_recalled=False,
        origin_confidence="low",
        reconciliation_status="unmatched",
    )
    assert can_manually_correct_message_origin(unresolved)
    assert not can_manually_correct_message_origin(
        SimpleNamespace(**{**vars(unresolved), "sender_role": "buyer"})
    )
    assert not can_manually_correct_message_origin(
        SimpleNamespace(**{**vars(unresolved), "is_recalled": True})
    )
    assert not can_manually_correct_message_origin(
        SimpleNamespace(**{**vars(unresolved), "origin_confidence": "high"})
    )
    assert not can_manually_correct_message_origin(
        SimpleNamespace(**{**vars(unresolved), "reconciliation_status": "manually_corrected"})
    )


def test_human_edit_and_policy_safety_boundaries():
    assert not substantial_human_edit("您好，可以发货。", "您好，可以发货！")
    assert substantial_human_edit("您好，可以发货。", "需要先核实现货，确认后我再回复您。")
    assert human_edit_delta("您好，可以发货。", "需要先核实现货，确认后回复")
    assert not is_safe_policy_sample("供应商成本价和 token 都在这里")
    assert is_safe_policy_sample("遇到库存问题先调用商品工具，再确认回复")
    assert infer_policy_intent("这件商品多少钱，可以优惠吗") == "price"
    assert infer_policy_intent("买家发起降价询问，需要按议价策略回复") == "price"


def test_candidate_dedup_is_structural_and_deterministic():
    candidate = ExtractedCandidate(
        candidate_type="reply_guideline",
        intent="shipping",
        trigger_conditions={"intent": "shipping"},
        scope={"account_id": "a-1"},
        proposed_rule="先核实发货时效，再向买家承诺。",
        response_guideline="使用工具确认后回复。",
        prohibited_behavior=("不得虚构",),
        required_tools=("product.search_products",),
        manual_review_conditions=("工具事实冲突",),
        source_message_ids=(1,),
    )
    assert candidate_dedup_key(candidate) == candidate_dedup_key(candidate)
    presentation_variant = ExtractedCandidate(
        **{
            **candidate.__dict__,
            "scope": {"account_id": " A-1 "},
            "proposed_rule": "先核实发货时效 再向买家承诺",
        }
    )
    assert candidate_dedup_key(candidate) == candidate_dedup_key(presentation_variant)
    changed = ExtractedCandidate(**{**candidate.__dict__, "proposed_rule": "不得承诺未确认的发货时间。"})
    assert candidate_dedup_key(candidate) != candidate_dedup_key(changed)


def test_candidate_decoder_accepts_safe_provider_format_variants():
    row = {"candidate_type": "reply_guideline", "source_message_ids": [1]}
    assert decode_candidate_rows(f"```json\n{[row]!r}\n```".replace("'", '"')) == [row]
    assert decode_candidate_rows(f"提炼结果如下：\n{[row]!r}".replace("'", '"')) == [row]
    assert decode_candidate_rows('{"candidates": [' + str(row).replace("'", '"') + "]}") == [row]
    assert decode_candidate_rows(str(row).replace("'", '"')) == [row]


def test_candidate_decoder_rejects_non_candidate_objects():
    try:
        decode_candidate_rows('{"status":"ok"}')
    except ReplyPolicyError as exc:
        assert exc.code == "POLICY_EXTRACTION_RESPONSE_INVALID"
    else:
        raise AssertionError("non-candidate object must fail closed")


def test_owner_scoped_admin_routes_are_registered_without_send_endpoint():
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    paths = app.openapi()["paths"]
    assert "/api/v1/admin/agent/conversation-sync/conversations/sync" in paths
    assert "/api/v1/admin/agent/conversation-sync/messages/sync" in paths
    assert "/api/v1/admin/agent/conversation-sync/accounts/sync" in paths
    assert "/api/v1/admin/agent/conversation-sync/overview" in paths
    assert "/api/v1/admin/agent/conversation-sync/queue" in paths
    assert "/api/v1/admin/agent/conversation-sync/queue/{sync_run_id}" in paths
    assert "/api/v1/admin/agent/conversation-sync/queue/{sync_run_id}/retry" in paths
    assert "/api/v1/admin/agent/reply-policies/candidates/{candidate_id}/approve" in paths
    assert "/api/v1/admin/agent/reply-policies/policies/{policy_id}/revise" in paths
    assert "/api/v1/admin/agent/reply-policies/unanswered" in paths
    assert "/api/v1/admin/agent/reply-policies/unanswered/{review_id}" in paths
    assert "/api/v1/admin/agent/reply-policies/unanswered/{review_id}/candidate" in paths
    assert "/api/v1/admin/agent/reply-policies/unanswered/{review_id}/dismiss" in paths
    relevant = "\n".join(path for path in paths if "conversation-sync" in path or "reply-policies" in path)
    assert "/send" not in relevant


def test_sync_schema_tracks_resumable_windows_without_raw_remote_payloads():
    cursor_columns = set(ConversationSyncCursor.__table__.columns.keys())
    run_columns = set(ConversationSyncRun.__table__.columns.keys())
    assert {"backfill_completed", "active_window_start_at", "active_window_end_at"} <= cursor_columns
    assert {"batch_id", "sync_mode", "window_start_at", "window_end_at", "page_count", "truncated"} <= run_columns
    assert {
        "retry_of_sync_run_id",
        "requested_by",
        "attempt",
        "heartbeat_at",
        "current_scope",
        "current_conversation_id",
        "processed_count",
        "total_count",
    } <= run_columns
    assert not cursor_columns.intersection({"raw_response", "authorization", "cookie"})
    assert not run_columns.intersection({"raw_response", "authorization", "cookie"})


def test_sync_diagnostics_are_safe_actionable_and_retry_aware():
    unavailable = _diagnostic("CONVERSATION_SYNC_REMOTE_UNAVAILABLE")
    assert unavailable == {
        "code": "CONVERSATION_SYNC_REMOTE_UNAVAILABLE",
        "title": "在线聊天连接不可用",
        "message": "账号未连接，或平台要求人工完成安全验证。",
        "action": "前往在线聊天连接该账号；如出现验证提示，先完成人工验证再重试。",
        "retryable": True,
        "severity": "warning",
    }
    deleted_account = _diagnostic("CONVERSATION_SYNC_ACCOUNT_NOT_FOUND")
    assert deleted_account is not None and deleted_account["retryable"] is False
    unknown = _diagnostic("CONVERSATION_SYNC_UNKNOWN")
    assert unknown is not None and unknown["code"] == "CONVERSATION_SYNC_UNKNOWN"
    assert "未分类" in unknown["message"]
    assert _diagnostic(None) is None


def test_unanswered_queue_routes_failures_and_natural_deferrals_without_sensitive_columns():
    assert answer_needs_human_review("provider_failed", None)
    assert answer_needs_human_review("generated", "这次没找到能对上的，你把完整型号发我看看")
    assert answer_needs_human_review("generated", "详细规格这里还没有，你把想看的型号发我")
    assert not answer_needs_human_review("generated", "这款现在有货，你要哪个颜色？")
    assert unanswered_failure_stage("validation_failed", "output_validation_failed") == "reply_validation"
    assert unanswered_failure_stage("tool_failed", "product_source_timeout") == "tool_grounding"
    assert unanswered_failure_stage("provider_failed", "provider_timeout") == "provider"
    assert unanswered_failure_stage("generated", None) == "answer_deferred"

    columns = set(AgentUnansweredReview.__table__.columns.keys())
    assert {"buyer_message", "context_messages_json", "product_evidence_json", "context_snapshot_json"} <= columns
    assert not columns.intersection({"system_prompt", "reasoning_content", "raw_response", "credentials", "cost_price"})

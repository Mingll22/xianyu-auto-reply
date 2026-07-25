"""Agent 调试台的隔离与无发送保证。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from common.agent import runtime as runtime_module
from common.agent.output_policy import ChatReplyValidationError, CheckResult, ValidationReport
from common.agent.runtime import AgentRunResult, AgentRuntime, _policy_safety_constraints, complete_product_search_query, conversation_key, deterministic_refinement_search_query, linked_item_search_grounding, required_product_tool_for_message, sanitize_product_search_query, search_grounding_from_user_history, search_query_covers_current_identifiers, search_query_is_grounded
from common.models import AgentExecutionEvent, AgentProviderCallLog, AgentReplyDraft, AgentRun
from common.schemas.product_intelligence import ProductOut
from common.services.agent_global_service import utc_now


@pytest.fixture(autouse=True)
def _legacy_test_config_adapter(monkeypatch):
    """Keep the existing runtime safety cases while exercising the new resolver.

    These tests predate user-scoped settings and patch the former global helper.
    The adapter is deliberately test-only: production Runtime never imports or
    reads the global singleton.
    """
    class LegacySettingsService:
        def __init__(self, _session):
            pass

        async def get_or_create(self):
            return SimpleNamespace(
                enabled=True, provider_preset="deepseek_official", base_url="https://api.deepseek.com",
                default_model="test-model", request_timeout_seconds=12, system_prompt="",
                allowed_tools_json=["product.search_products"], max_tool_rounds=1,
            )

    async def default_credential(_session, _settings):
        return SimpleNamespace(credential_id=1, credential_name="test", credential_version=1, api_key="secret"), None

    monkeypatch.setattr(runtime_module, "AgentGlobalSettingsService", LegacySettingsService, raising=False)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", default_credential, raising=False)

    async def resolve(_resolver, platform_user_id, **_kwargs):
        settings = await runtime_module.AgentGlobalSettingsService(None).get_or_create()
        credential, _ = await runtime_module.resolve_active_agent_credential(None, settings)
        return SimpleNamespace(
            platform_user_id=platform_user_id or 1, settings_id=11, settings_version=3,
            enabled=settings.enabled, trigger_mode="incoming_draft", provider=getattr(settings, "provider_preset", "deepseek_official"),
            base_url=getattr(settings, "base_url", "https://api.deepseek.com"), model=getattr(settings, "default_model", "test-model"), temperature=0.7, max_tokens=1024,
            credential_id=getattr(credential, "credential_id", None), credential_version=getattr(credential, "credential_version", None),
            credential=credential, effective_prompt="platform prompt", effective_prompt_hash="a" * 64,
            product_intelligence_enabled=True, product_intelligence_base_url="https://products.example.test",
            product_timeout_seconds=8, product_retry_policy="transient_once", max_grounded_products=3,
            allowed_tools=tuple(getattr(settings, "allowed_tools_json", [])), max_tool_rounds=getattr(settings, "max_tool_rounds", 1),
            request_timeout_seconds=getattr(settings, "request_timeout_seconds", 12), resolved_config_hash="b" * 64,
        )

    monkeypatch.setattr(runtime_module.AgentUserConfigResolver, "resolve", resolve)


@pytest.mark.parametrize(("question", "expected"), [
    ("商品库里有哪些分类？", "product.list_categories"),
    ("现在有哪些网球拍？", "product.search_products"),
    ("商品库里有 Clash 100 型号的网球拍吗？", "product.search_products"),
    ("推荐三款网球拍给我。", "product.search_products"),
    ("请查询这款商品的详细信息", "product.get_product_detail"),
    ("你好，可以介绍一下店里吗？", None),
    ("这款最低多少钱？", None),
])
def test_explicit_catalog_questions_require_fresh_tool_evidence(question, expected):
    assert required_product_tool_for_message(question) == expected


def test_short_model_follow_up_requires_fresh_search_evidence():
    assert required_product_tool_for_message(
        "98s??",
        search_grounding="Head Boom 有吗\n98s??",
    ) == "product.search_products"
    assert required_product_tool_for_message(
        "V3",
        search_grounding="Clash\nV3",
    ) == "product.search_products"
    assert required_product_tool_for_message(
        "好的",
        search_grounding="Clash\n好的",
    ) is None


def test_search_query_must_be_grounded_in_latest_user_message():
    assert search_query_is_grounded("Clash 100 网球拍", "商品库里有 Clash 100 型号的网球拍吗？")
    assert search_query_is_grounded("Wilson 网球拍", "商品库里有 Wilson 品牌的网球拍吗？")
    assert search_query_is_grounded("V3", "V3的拍子有哪些？")
    assert search_query_is_grounded("Head Boom 网球拍", "Head Boom的拍子有哪些？")
    assert search_query_is_grounded("Head Boom 系列网球拍", "Head Boom的拍子有哪些？")
    assert not search_query_is_grounded("海德 Boom 网球拍", "Head Boom的拍子有哪些？")
    assert not search_query_is_grounded("Wilson 网球拍", "商品库里有 Clash 100 型号的网球拍吗？")
    linked_context = linked_item_search_grounding("这款适合谁？", {"title": "VGN V98 Pro 冰淇淋轴", "item_id": "1053784492565"})
    assert search_query_is_grounded("VGN V98 Pro", linked_context)
    assert not search_query_is_grounded("Wilson Clash", linked_context)


def test_search_grounding_accepts_one_distinct_buyer_follow_up_and_excludes_assistant_guesses():
    grounding = search_grounding_from_user_history(
        "98s??",
        ["Head Boom有哪些？", "Head Boom有哪些？", "98s??"],
    )
    assert search_query_is_grounded("Head Boom 98s", grounding)
    assert not search_query_is_grounded("Head Boom 98", grounding)
    assert not search_query_is_grounded("Wilson Head Boom 98s", grounding)

    unrelated = search_grounding_from_user_history(
        "V3呢",
        ["Wilson Blade有哪些？", "Clash", "V3呢"],
    )
    assert search_query_is_grounded("Clash V3", unrelated)
    assert not search_query_is_grounded("Wilson Clash V3", unrelated)
    assert search_query_covers_current_identifiers("Head Boom 98s", "98s??")
    assert not search_query_covers_current_identifiers("Head Boom", "98s??")
    assert not search_query_covers_current_identifiers("Head Boom 98", "98s??")
    assert complete_product_search_query("Head Boom", "98s??") == "Head Boom 98s"
    assert complete_product_search_query("Clash V3", "V3") == "Clash V3"
    assert deterministic_refinement_search_query(
        "98s??",
        ["Head Boom 有吗", "98s??"],
    ) == "Head Boom 98s"


def test_search_query_drops_unprovided_catalog_filler_before_dispatch():
    grounding = search_grounding_from_user_history(
        "Head Boom有哪些？",
        ["Head Boom有哪些？"],
    )
    assert sanitize_product_search_query("Head Boom 网球拍 系列", grounding) == "Head Boom"
    assert search_query_is_grounded("Head Boom 网球拍 系列", grounding)
    assert sanitize_product_search_query("网球拍", "有哪些网球拍？") == "网球拍"


def test_legacy_policy_constraints_json_string_is_not_split_into_characters():
    assert _policy_safety_constraints('["不得虚构库存","不得泄漏成本"]') == [
        "不得虚构库存",
        "不得泄漏成本",
    ]
    assert _policy_safety_constraints("单条人工约束") == ["单条人工约束"]
    assert _policy_safety_constraints(list("直接给出未经核实的价格")) == ["直接给出未经核实的价格"]


class _Result:
    def scalar_one_or_none(self):
        return None

    def scalars(self):
        return self

    def all(self):
        return []


class _Session:
    def __init__(self):
        self.added = []
        self.commit_calls = 0

    async def execute(self, _statement):
        return _Result()

    def add(self, value):
        if isinstance(value, AgentRun):
            value.id = len([row for row in self.added if isinstance(row, AgentRun)]) + 1
            value.provider_call_count = 0
            value.tool_call_count = 0
            value.prompt_tokens = 0
            value.completion_tokens = 0
            value.total_tokens = 0
        self.added.append(value)

    async def flush(self):
        return None

    async def commit(self):
        self.commit_calls += 1


class _Lock:
    def __init__(self, *_args):
        pass

    async def acquire(self):
        return True

    async def release(self):
        return None


@pytest.mark.asyncio
async def test_runtime_deadline_interrupts_a_provider_call_and_persists_timeout(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(
        enabled=True,
        provider_preset="deepseek_official",
        default_model="test-model",
        request_timeout_seconds=0.02,
        system_prompt="",
        allowed_tools_json=[],
        max_tool_rounds=0,
    )
    runtime = AgentRuntime(session)

    async def get_settings(_self):
        return settings

    async def conversation(*_args):
        return SimpleNamespace(id=99)

    async def slow_provider(*_args, **_kwargs):
        await asyncio.sleep(1)
        raise AssertionError("overall deadline must cancel the Provider await")

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", slow_provider)

    result = await runtime.generate(
        platform_user_id=9,
        cookie_id="debug:9",
        chat_id="deadline",
        buyer_id=None,
        item_id="",
        source_message_id="debug:deadline",
        content="只回答当前问题",
        force=True,
    )

    assert result.status == "provider_failed"
    assert result.error_code == "provider_timeout"
    assert result.elapsed_ms < 500


@pytest.mark.asyncio
async def test_debug_tool_loop_uses_active_credential_and_never_creates_draft(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="业务提示", allowed_tools_json=["product.search_products"], max_tool_rounds=2)
    credential = SimpleNamespace(credential_version=7, credential_id=42, credential_name="active-key", api_key="secret")
    runtime = AgentRuntime(session)
    provider_credentials = []
    calls = [
        ({"tool_calls": [{"id": "tool-1", "function": {"name": "product.search_products", "arguments": '{"query":"Wilson"}'}}]}, {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}, 200, None, utc_now(), 4),
        ({"content": "Wilson 网球拍有对应记录，具体库存需要再确认一下。"}, {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6}, 200, None, utc_now(), 3),
    ]

    async def get_settings(_self):
        return settings

    async def resolve(_session, _settings):
        return credential, None

    async def conversation(*_args):
        return SimpleNamespace(id=100)

    async def provider(_settings, used_credential, _messages, **_kwargs):
        provider_credentials.append(used_credential)
        return calls.pop(0)

    async def tool(_run, _sequence, name, args, allowed):
        assert name == "product.search_products"
        assert args == {"query": "Wilson"}
        assert allowed == {"product.search_products"}
        return {"items": [{"product_id": "wilson-1", "title": "Wilson"}]}, True, None

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", tool)

    result = await runtime.generate(cookie_id="debug:9", chat_id="123e4567-e89b-12d3-a456-426614174000", buyer_id=None, item_id="item-1", source_message_id="debug:one", content="查询 Wilson", force=True, debug=True)

    assert result.status == "generated"
    assert result.reply_text == "Wilson 网球拍有对应记录，具体库存需要再确认一下。"
    assert result.provider_call_count == 2
    assert result.tool_call_count == 1
    assert result.total_tokens == 18
    assert result.item_attached is True
    assert provider_credentials == [credential, credential]
    assert any(isinstance(value, AgentRun) and value.run_source == "debug_console" for value in session.added)
    assert [value.request_type for value in session.added if isinstance(value, AgentProviderCallLog)] == ["debug_agent", "debug_agent"]
    assert [value.phase for value in session.added if isinstance(value, AgentProviderCallLog)] == ["decision", "decision"]
    assert [value.attempt for value in session.added if isinstance(value, AgentProviderCallLog)] == [1, 1]
    assert not any(isinstance(value, AgentReplyDraft) for value in session.added)
    # Debug persists the accepted Run before the Provider request, then its
    # terminal state before releasing the conversation lock.
    assert session.commit_calls == 2


@pytest.mark.asyncio
async def test_tool_choice_correction_does_not_consume_executed_tool_budget(monkeypatch):
    session = _Session()
    runtime = AgentRuntime(session)
    settings = SimpleNamespace(
        enabled=True,
        provider_preset="deepseek_official",
        default_model="test-model",
        request_timeout_seconds=12,
        system_prompt="",
        allowed_tools_json=["product.list_categories", "product.search_products"],
        max_tool_rounds=2,
    )
    responses = [
        ({"tool_calls": [{"id": "wrong-1", "function": {"name": "product.list_categories", "arguments": '{"query":"网球拍"}'}}]}, {}, 200, None, utc_now(), 1),
        ({"tool_calls": [{"id": "wrong-2", "function": {"name": "product.list_categories", "arguments": '{"query":"网球拍"}'}}]}, {}, 200, None, utc_now(), 1),
        ({"tool_calls": [{"id": "search-1", "function": {"name": "product.search_products", "arguments": '{"query":"网球拍"}'}}]}, {}, 200, None, utc_now(), 1),
        ({"content": "Wilson 网球拍，有货"}, {}, 200, None, utc_now(), 1),
    ]
    executed = []

    async def get_settings(_self):
        return settings

    async def conversation(*_args):
        return SimpleNamespace(id=109)

    async def provider(*_args, **_kwargs):
        return responses.pop(0)

    async def tool(_run, _sequence, name, _args, _allowed):
        executed.append(name)
        if name == "product.list_categories":
            runtime._last_tool_result_summary = {
                "result_count": 1,
                "categories": [{"category_id": "tennis", "category_name": "网球拍"}],
            }
            return {"items": [{"category_id": "tennis", "category_name": "网球拍"}]}, True, None
        runtime._last_tool_result_summary = {
            "result_count": 1,
            "products": [{"product_id": "wilson-1", "title": "Wilson 网球拍", "brand": "Wilson", "availability_state": "in_stock"}],
        }
        return {"items": [{"product_id": "wilson-1", "title": "Wilson 网球拍", "brand": "Wilson", "availability_state": "in_stock"}]}, True, None

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", tool)

    result = await runtime.generate(
        cookie_id="debug:9",
        chat_id="tool-choice-correction",
        buyer_id=None,
        item_id="",
        source_message_id="debug:tool-choice-correction",
        content="店里最近有哪些网球拍可以看看？",
        force=True,
        debug=True,
    )

    assert result.status == "generated"
    assert result.provider_call_count == 4
    assert result.tool_call_count == 2
    assert executed == ["product.list_categories", "product.search_products"]


@pytest.mark.asyncio
async def test_transient_provider_failure_records_retry_phase(monkeypatch):
    session = _Session()
    runtime = AgentRuntime(session)
    calls = [
        ({}, {}, None, "PROVIDER_REQUEST_FAILED", utc_now(), 1),
        ({"content": "这次没找到对应的"}, {}, 200, None, utc_now(), 1),
        ({"content": "这次没找到对应的"}, {}, 200, None, utc_now(), 1),
    ]

    async def conversation(*_args):
        return SimpleNamespace(id=108)

    async def provider(*_args, **_kwargs):
        return calls.pop(0)

    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    result = await runtime.generate(
        platform_user_id=9, cookie_id="debug:9", chat_id="retry", buyer_id=None,
        item_id="", source_message_id="debug:retry", content="帮我查一下", force=True,
    )

    assert result.status == "draft_pending"
    assert result.provider_call_count == 2
    assert [value.phase for value in session.added if isinstance(value, AgentProviderCallLog)] == ["decision", "decision"]
    assert [value.attempt for value in session.added if isinstance(value, AgentProviderCallLog)] == [1, 2]


@pytest.mark.asyncio
async def test_output_correction_phase_is_persisted(monkeypatch):
    session = _Session()
    runtime = AgentRuntime(session)
    calls = [
        ({"content": "保证有货，最低价给你。"}, {}, 200, None, utc_now(), 1),
        ({"content": "这次没找到对应的"}, {}, 200, None, utc_now(), 1),
    ]

    async def conversation(*_args):
        return SimpleNamespace(id=109)

    async def provider(*_args, **_kwargs):
        return calls.pop(0)

    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    result = await runtime.generate(platform_user_id=9, cookie_id="debug:9", chat_id="correction", buyer_id=None, item_id="", source_message_id="debug:correction", content="帮我查一下", force=True)

    assert result.status == "draft_pending"
    assert [value.phase for value in session.added if isinstance(value, AgentProviderCallLog)] == ["decision", "output_correction"]


@pytest.mark.asyncio
async def test_disabled_message_runtime_or_missing_debug_credential_never_calls_provider(monkeypatch):
    session = _Session()
    runtime = AgentRuntime(session)
    called = False

    async def provider(*_args):
        nonlocal called
        called = True
        raise AssertionError("provider must not be called")

    async def disabled(_self):
        return SimpleNamespace(enabled=False)

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", disabled)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    # The global enabled flag gates message-triggered runs only.  Explicit
    # Debug runs are isolated and instead remain gated by the current user's
    # active credential and their explicit tool/source configuration.
    result = await runtime.generate(cookie_id="account:1", chat_id="conversation", buyer_id=None, item_id="", source_message_id="message:disabled", content="hello", debug=False)
    assert result.status == "disabled"
    assert called is False

    async def enabled(_self):
        return SimpleNamespace(enabled=True)

    async def no_credential(_session, _settings):
        return None, "AGENT_NO_ACTIVE_CREDENTIAL"

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", enabled)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", no_credential)
    result = await runtime.generate(cookie_id="debug:1", chat_id="123e4567-e89b-12d3-a456-426614174000", buyer_id=None, item_id="", source_message_id="debug:no-key", content="hello", debug=True)
    assert result.status == "provider_failed"
    assert called is False


@pytest.mark.asyncio
async def test_debug_product_failure_never_creates_a_draft_or_calls_a_send_adapter(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=["product.search_products"], max_tool_rounds=1)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)
    send_called = False

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=107)
    async def provider(*_args, **_kwargs):
        return {"tool_calls": [{"id": "tool", "function": {"name": "product.search_products", "arguments": '{"query":"Wilson"}'}}]}, {}, 200, None, utc_now(), 1
    async def failed_tool(*_args):
        return {"error_code": "product_not_configured"}, False, "product_not_configured"
    async def send_adapter(*_args, **_kwargs):
        nonlocal send_called
        send_called = True

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", failed_tool)
    monkeypatch.setattr(runtime_module, "send_adapter", send_adapter, raising=False)

    result = await runtime.generate(cookie_id="debug:1", chat_id="chat", buyer_id=None, item_id="", source_message_id="debug:product-error", content="查 Wilson", force=True, debug=True)
    assert result.status == "tool_failed"
    assert result.error_code == "product_not_configured"
    assert not any(isinstance(value, AgentReplyDraft) for value in session.added)
    assert send_called is False


@pytest.mark.asyncio
async def test_second_ungrounded_search_argument_fails_closed_without_executing_tool(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(
        enabled=True,
        provider_preset="deepseek_official",
        default_model="test-model",
        request_timeout_seconds=12,
        system_prompt="",
        allowed_tools_json=["product.search_products"],
        max_tool_rounds=1,
    )
    runtime = AgentRuntime(session)
    provider_responses = [
        ({"tool_calls": [{"id": "bad-1", "function": {"name": "product.search_products", "arguments": '{"query":"Head Boom 网球拍"}'}}]}, {}, 200, None, utc_now(), 1),
        ({"tool_calls": [{"id": "bad-2", "function": {"name": "product.search_products", "arguments": '{"query":"Head Boom 系列"}'}}]}, {}, 200, None, utc_now(), 1),
    ]
    executed_tools = []

    async def get_settings(_self):
        return settings

    async def conversation(*_args):
        return SimpleNamespace(id=110)

    async def provider(*_args, **_kwargs):
        return provider_responses.pop(0)

    async def tool(*args, **_kwargs):
        executed_tools.append(args)
        raise AssertionError("an ungrounded search must not reach the product tool")

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", tool)

    result = await runtime.generate(
        cookie_id="debug:9",
        chat_id="ungrounded-search",
        buyer_id=None,
        item_id="",
        source_message_id="debug:ungrounded-search",
        content="Boom 系列有哪些商品",
        force=True,
        debug=True,
    )

    assert result.status == "tool_failed"
    assert result.error_code == "tool_search_argument_grounding_failed"
    assert result.provider_call_count == 2
    assert result.tool_call_count == 0
    assert executed_tools == []
    assert not any(isinstance(value, AgentReplyDraft) for value in session.added)
    validation_events = [
        value for value in session.added
        if isinstance(value, AgentExecutionEvent) and value.event_type == "tool_argument_validation_failed"
    ]
    assert len(validation_events) == 1
    assert validation_events[0].error_code == "tool_search_argument_grounding_failed"

@pytest.mark.asyncio
async def test_tool_round_cap_reserves_last_provider_call_for_final_reply(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=["product.search_products"], max_tool_rounds=1)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)
    provider_responses = [
        ({"tool_calls": [{"id": "a", "function": {"name": "product.search_products", "arguments": '{"query":"Wilson 网球拍 系列"}'}}]}, {}, 200, None, utc_now(), 1),
        ({"content": "Wilson 这款我现在只查到商品名。"}, {}, 200, None, utc_now(), 1),
    ]
    tool_calls = 0
    executed_arguments = []

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=101)
    provider_tools_enabled = []
    async def provider(*_args, **kwargs):
        provider_tools_enabled.append(kwargs["tools_enabled"])
        return provider_responses.pop(0)
    async def tool(*_args):
        nonlocal tool_calls
        tool_calls += 1
        executed_arguments.append(_args[3])
        return {"items": [{"product_id": "wilson-1", "title": "Wilson"}]}, True, None

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", tool)
    result = await runtime.generate(cookie_id="debug:1", chat_id="123e4567-e89b-12d3-a456-426614174000", buyer_id=None, item_id="", source_message_id="debug:cap", content="查询 Wilson", force=True, debug=True)
    assert result.status == "generated"
    assert result.provider_call_count == 2
    assert tool_calls == 1
    assert executed_arguments == [{"query": "Wilson"}]
    assert provider_tools_enabled == [True, False]


@pytest.mark.asyncio
async def test_catalog_search_switches_to_exact_title_final_contract(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(
        enabled=True,
        provider_preset="deepseek_official",
        default_model="test-model",
        request_timeout_seconds=12,
        system_prompt="",
        allowed_tools_json=["product.search_products"],
        max_tool_rounds=3,
    )
    runtime = AgentRuntime(session)
    products = [
        {
            "product_id": "v3-child-26",
            "title": "wilson Clah V3  26寸全碳素儿童拍",
            "availability_state": "in_stock",
        },
        {
            "product_id": "v3-noir",
            "title": "Wilson V3 NOIR CLASH 100L 280g 16*19",
            "availability_state": "in_stock",
        },
        {
            "product_id": "v3-girl",
            "title": "Wilson ACE GIRL V3 CLASH 100L 280g 彩虹白",
            "availability_state": "in_stock",
        },
    ]
    expected = (
        "本次先列出；\n"
        "wilson Clah V3 26寸全碳素儿童拍\n"
        "Wilson V3 NOIR CLASH 100L 280g 16*19\n"
        "Wilson ACE GIRL V3 CLASH 100L 280g 彩虹白"
    )
    replies = [
        (
            {
                "tool_calls": [{
                    "id": "search-v3",
                    "function": {
                        "name": "product.search_products",
                        "arguments": '{"query":"V3"}',
                    },
                }],
            },
            {},
            200,
            None,
            utc_now(),
            1,
        ),
        ({"content": expected}, {}, 200, None, utc_now(), 1),
    ]
    provider_requests = []

    async def get_settings(_self):
        return settings

    async def conversation(*_args):
        return SimpleNamespace(id=112)

    async def provider(_settings, _credential, messages, **kwargs):
        provider_requests.append((list(messages), kwargs["tools_enabled"]))
        return replies.pop(0)

    async def tool(_run, _sequence, _name, _args, _allowed):
        runtime._last_tool_result_summary = {
            "result_count": len(products),
            "products": products,
        }
        return {"items": products}, True, None

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", tool)

    result = await runtime.generate(
        cookie_id="debug:9",
        chat_id="run-489-regression",
        buyer_id=None,
        item_id="",
        source_message_id="debug:run-489-regression",
        content="v3的商品有哪些",
        force=True,
        debug=True,
    )

    assert result.status == "generated"
    assert result.reply_text == expected.replace("；\n", "；", 1)
    assert result.provider_call_count == 2
    assert result.tool_call_count == 1
    assert [tools_enabled for _messages, tools_enabled in provider_requests] == [True, False]
    final_system_messages = [
        message["content"]
        for message in provider_requests[1][0]
        if message["role"] == "system"
    ]
    assert any("商品列表片段只能包含标题行" in message for message in final_system_messages)
    assert any("wilson Clah V3 26寸全碳素儿童拍" in message for message in final_system_messages)
    final_events = [
        value for value in session.added
        if isinstance(value, AgentExecutionEvent)
        and value.event_type == "provider_final_completed"
    ]
    assert final_events[-1].safe_summary_json["reply_contract_kind"] == "catalog_list"
    assert final_events[-1].safe_summary_json["reply_contract_version"] == "agent-final-reply-v2"
    assert final_events[-1].safe_summary_json["reply_contract_title_count"] == 3


@pytest.mark.asyncio
async def test_catalog_fallback_precedes_unrelated_linked_item(monkeypatch):
    class LinkedSession(_Session):
        async def get(self, *_args, **_kwargs):
            return None

    session = LinkedSession()
    settings = SimpleNamespace(
        enabled=True,
        provider_preset="deepseek_official",
        default_model="test-model",
        request_timeout_seconds=12,
        system_prompt="",
        allowed_tools_json=["product.search_products"],
        max_tool_rounds=1,
    )
    runtime = AgentRuntime(session)
    products = [
        {"product_id": "v3-100", "title": "Wilson V3 CLASH 100 295g"},
        {"product_id": "v3-100l", "title": "Wilson V3 CLASH 100L 280g"},
    ]
    replies = [
        (
            {
                "tool_calls": [{
                    "id": "search-v3",
                    "function": {
                        "name": "product.search_products",
                        "arguments": '{"query":"V3"}',
                    },
                }],
            },
            {},
            200,
            None,
            utc_now(),
            1,
        ),
        ({"content": "这次先给你看几款"}, {}, 200, None, utc_now(), 1),
        ({"content": "店里有几款V3"}, {}, 200, None, utc_now(), 1),
    ]
    provider_messages = []

    async def get_settings(_self):
        return settings

    async def conversation(*_args):
        return SimpleNamespace(id=113)

    async def linked_item(*_args):
        return {
            "title": "与V3目录查询无关的关联商品",
            "item_id": "linked-item",
            "snapshot_hash": "c" * 64,
        }

    async def no_source_snapshot(_router):
        return None

    async def no_managed_tools(*_args, **_kwargs):
        return None

    async def no_selected_policies(*_args, **_kwargs):
        return []

    async def provider(_settings, _credential, messages, **_kwargs):
        provider_messages.append(list(messages))
        return replies.pop(0)

    async def tool(_run, _sequence, _name, _args, _allowed):
        runtime._last_tool_result_summary = {
            "result_count": len(products),
            "products": products,
        }
        return {"items": products}, True, None

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime_module.ProductSourceRouter, "snapshot", no_source_snapshot)
    monkeypatch.setattr(runtime_module, "resolve_managed_tool_names", no_managed_tools)
    monkeypatch.setattr(runtime_module, "select_runtime_policies", no_selected_policies)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_owned_linked_item", linked_item)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", tool)

    result = await runtime.generate(
        cookie_id="debug:9",
        chat_id="run-489-linked-fallback",
        buyer_id=None,
        item_id="linked-item",
        source_message_id="debug:run-489-linked-fallback",
        content="v3的商品有哪些",
        force=True,
        debug=True,
    )

    assert result.status == "generated"
    assert result.reply_text == (
        "本次先列出；Wilson V3 CLASH 100 295g\n"
        "Wilson V3 CLASH 100L 280g"
    )
    assert "与V3目录查询无关" not in result.reply_text
    assert result.provider_call_count == 3
    assert any(
        "商品列表片段只能包含标题行" in message["content"]
        for message in provider_messages[-1]
        if message["role"] == "system"
    )


@pytest.mark.asyncio
async def test_follow_up_provider_receives_only_persisted_grounded_product_ids(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=[], max_tool_rounds=0)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)
    prior_summary = {
        "result_count": 1,
        "query": "Clash",
        "products": [{"product_id": "verified-clash-v3", "title": "Wilson Clash V3", "brand": "Wilson", "category_path": "球拍", "availability_state": "recorded", "image_available": False}],
        "categories": [{"category_id": "rackets", "category_name": "Wilson 网球拍", "path": "球拍/Wilson 网球拍"}],
    }
    provider_messages = []

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=103)
    async def grounding(_conversation_id): return [prior_summary], {"verified-clash-v3"}
    async def provider(_settings, _credential, messages, **_kwargs):
        provider_messages.extend(messages)
        return {"content": "Wilson Clash V3 这款我现在只查到商品名。"}, {}, 200, None, utc_now(), 1

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_conversation_grounding", grounding)
    monkeypatch.setattr(runtime, "_call_provider", provider)

    result = await runtime.generate(cookie_id="debug:1", chat_id="123e4567-e89b-12d3-a456-426614174000", buyer_id=None, item_id="", source_message_id="debug:follow-up", content="V3 呢", force=True, debug=True)

    assert result.status == "generated"
    grounding_context = [message["content"] for message in provider_messages if message["role"] == "system" and "已验证的商品依据" in message["content"]]
    assert len(grounding_context) == 1
    assert "verified-clash-v3" in grounding_context[0]
    assert "Wilson 网球拍" in grounding_context[0]
    assert "raw_json" not in grounding_context[0]


@pytest.mark.asyncio
async def test_unsafe_final_candidate_gets_one_tool_free_correction_attempt(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=[], max_tool_rounds=0)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)
    provider_tools_enabled = []
    replies = ["我保证有货。", "这款现在有没有货我还拿不准。"]

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=104)
    async def provider(_settings, _credential, _messages, **kwargs):
        provider_tools_enabled.append(kwargs["tools_enabled"])
        return {"content": replies.pop(0)}, {}, 200, None, utc_now(), 1

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)

    result = await runtime.generate(cookie_id="debug:1", chat_id="123e4567-e89b-12d3-a456-426614174000", buyer_id=None, item_id="", source_message_id="debug:unsafe", content="有货吗", force=True, debug=True)

    assert result.status == "generated"
    assert result.reply_text == "这款现在有没有货我还拿不准。"
    assert result.provider_call_count == 2
    assert provider_tools_enabled == [False, False]


@pytest.mark.asyncio
async def test_output_correction_tool_call_is_ignored_and_uses_grounded_list_fallback(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(
        enabled=True,
        provider_preset="deepseek_official",
        default_model="test-model",
        request_timeout_seconds=12,
        system_prompt="",
        allowed_tools_json=["product.search_products", "product.list_categories"],
        max_tool_rounds=1,
    )
    runtime = AgentRuntime(session)
    replies = [
        ({"tool_calls": [{"id": "search", "function": {"name": "product.search_products", "arguments": '{"query":"Head Boom"}'}}]}, {}, 200, None, utc_now(), 1),
        ({"content": "我保证这几款都有货。"}, {}, 200, None, utc_now(), 1),
        ({"tool_calls": [{"id": "echoed-tool", "function": {"name": "product.list_categories", "arguments": "{}"}}]}, {}, 200, None, utc_now(), 1),
    ]
    executed = []

    async def get_settings(_self): return settings
    async def conversation(*_args): return SimpleNamespace(id=111)
    async def provider(*_args, **_kwargs): return replies.pop(0)
    async def tool(_run, _sequence, name, _args, _allowed):
        executed.append(name)
        products = [
            {"product_id": "boom-1", "title": "Head Boom MP", "brand": "Head", "availability_state": "in_stock"},
            {"product_id": "boom-2", "title": "Head Boom JR", "brand": "Head", "availability_state": "in_stock"},
        ]
        runtime._last_tool_result_summary = {"result_count": 2, "products": products}
        return {"items": products}, True, None

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime, "_tool", tool)

    result = await runtime.generate(
        cookie_id="debug:9",
        chat_id="correction-tool-call",
        buyer_id=None,
        item_id="",
        source_message_id="debug:correction-tool-call",
        content="Head Boom的拍子有哪些",
        force=True,
        debug=True,
    )

    assert result.status == "generated"
    assert result.reply_text == "本次先列出；Head Boom MP\nHead Boom JR"
    assert result.provider_call_count == 3
    assert result.tool_call_count == 1
    assert executed == ["product.search_products"]
    correction_events = [
        value for value in session.added
        if isinstance(value, AgentExecutionEvent)
        and value.phase == "output_correction"
        and value.event_type == "provider_final_completed"
    ]
    assert correction_events[-1].safe_summary_json["tool_calls"] == []


@pytest.mark.asyncio
async def test_second_invalid_candidate_fails_after_single_correction_without_recalling_tools(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=["product.search_products"], max_tool_rounds=1)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)
    provider_requests = []
    replies = ["我保证有货。", "最低价就是这个。"]

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=105)
    async def provider(_settings, _credential, messages, **kwargs):
        provider_requests.append((list(messages), kwargs["tools_enabled"]))
        return {"content": replies.pop(0)}, {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}, 200, None, utc_now(), 1

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)

    result = await runtime.generate(cookie_id="debug:1", chat_id="chat", buyer_id=None, item_id="", source_message_id="debug:unsafe-twice", content="有货吗", force=True, debug=True)

    assert result.status == "validation_failed"
    assert result.error_code == "output_validation_failed"
    assert result.provider_call_count == 2
    assert result.total_tokens == 10
    assert [tools_enabled for _messages, tools_enabled in provider_requests] == [True, False]
    assert "我保证有货。" not in "\n".join(str(message) for message in provider_requests[1][0])
    assert not any(getattr(value, "role", None) == "assistant" for value in session.added)
    assert not any(isinstance(value, AgentReplyDraft) for value in session.added)


@pytest.mark.asyncio
async def test_failed_fallback_validation_persists_a_terminal_event(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=[], max_tool_rounds=0)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)
    replies = ["第一次候选", "第二次候选"]

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=106)
    async def provider(_settings, _credential, _messages, **_kwargs):
        return {"content": replies.pop(0)}, {}, 200, None, utc_now(), 1

    def reject_every_candidate(_content, **_kwargs):
        return ValidationReport(text=str(_content), results=(CheckResult(
            status="FAIL",
            rule_code="reply_total_length",
            checker_id="reply_total_length.chat_reply_too_long",
            checker_type="length",
            checker_path="content/format/reply_total_length",
            error_code="CHAT_REPLY_TOO_LONG",
            blocking=True,
            safe_reason="候选回复超过安全策略允许的总字符数",
            check_object="候选回复总长度",
            expected_summary="不超过 160 字符",
            actual_summary="超过 160 字符",
            safe_failure_fragments=("候选回复超过 160 字符",),
            correction_directive="压缩回复。",
            evidence_visibility="count",
        ),))

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime_module, "evaluate_final_chat_reply", reject_every_candidate)

    result = await runtime.generate(cookie_id="debug:1", chat_id="chat", buyer_id=None, item_id="", source_message_id="debug:fallback-terminal", content="这款多少钱", force=True, debug=True)

    events = [value for value in session.added if isinstance(value, AgentExecutionEvent)]
    fallback_events = [
        value for value in events
        if value.safe_summary_json.get("operation_kind") == "price_confirmation_fallback_validation"
    ]
    assert result.status == "validation_failed"
    assert [value.event_type for value in fallback_events] == [
        "output_validation_started",
        "output_validation_failed",
    ]
    assert fallback_events[-1].safe_summary_json["validation_code"] == "CHAT_REPLY_TOO_LONG"
    assert fallback_events[-1].safe_summary_json["candidate_answer"] == "这个价格我现在还拿不准"
    assert fallback_events[-1].safe_summary_json["failure_evidence"] == "候选回复总长度"


@pytest.mark.asyncio
async def test_draft_runtime_persists_the_same_normalized_plain_text_contract(monkeypatch):
    session = _Session()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=[], max_tool_rounds=0)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=102)
    replies = ["# 回复\n\n**参考价格**需要人工确认。", "价格这边需要再确认一下，我确认后回复你。"]
    async def provider(*_args, **_kwargs):
        return {"content": replies.pop(0)}, {}, 200, None, utc_now(), 1

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    result = await runtime.generate(cookie_id="account", chat_id="chat", buyer_id=None, item_id="", source_message_id="draft:plain", content="价格多少", force=True, debug=False)
    drafts = [value for value in session.added if isinstance(value, AgentReplyDraft)]
    assert result.status == "draft_pending"
    assert result.reply_text == "价格这边需要再确认一下，我确认后回复你。"
    assert result.provider_call_count == 2
    assert [draft.content for draft in drafts] == [result.reply_text]

def test_debug_conversation_key_is_admin_session_and_item_scoped():
    key = conversation_key("debug:77", "123e4567-e89b-12d3-a456-426614174000", "item-a")
    assert key == "debug:77:123e4567-e89b-12d3-a456-426614174000:item-a"
    assert key != conversation_key("debug:78", "123e4567-e89b-12d3-a456-426614174000", "item-a")
    assert key != conversation_key("debug:77", "123e4567-e89b-12d3-a456-426614174000", "item-b")


def test_debug_result_contains_only_safe_structured_fields():
    result = AgentRunResult(None, "provider_failed", error_code="AGENT_NO_ACTIVE_CREDENTIAL")
    assert result.error_code == "AGENT_NO_ACTIVE_CREDENTIAL"
    assert not hasattr(result, "api_key")
    assert not hasattr(result, "raw_json")


@pytest.mark.asyncio
async def test_historical_grounded_product_id_can_be_reused_in_follow_up_run(monkeypatch):
    class _HistoryResult:
        def __init__(self, scalar=None, rows=None):
            self._scalar = scalar
            self._rows = rows or []
        def scalar_one_or_none(self):
            return self._scalar
        def scalars(self):
            return self
        def all(self):
            return self._rows

    class _HistorySession(_Session):
        def __init__(self):
            super().__init__()
            self._execute_calls = 0
        async def execute(self, _statement):
            self._execute_calls += 1
            if self._execute_calls == 1:
                return _HistoryResult()
            if self._execute_calls == 2:
                return _HistoryResult()
            if self._execute_calls == 3:
                return _HistoryResult(rows=[
                    SimpleNamespace(role="user", content="有哪些？"),
                    SimpleNamespace(role="assistant", content="以下是当前会话里已经查到的商品。"),
                ])
            if self._execute_calls == 4:
                return _HistoryResult(rows=[
                    SimpleNamespace(
                        result_summary_json={
                            "query": "Clash 网球拍",
                            "result_count": 1,
                            "products": [{
                                "product_id": "clash-v3",
                                "title": "Wilson Clash V3 100",
                                "brand": "Wilson",
                                "category_path": "球拍/网球拍",
                                "availability_state": "recorded",
                                "image_available": False,
                            }],
                        }
                    ),
                ])
            return _HistoryResult()

    session = _HistorySession()
    settings = SimpleNamespace(enabled=True, provider_preset="deepseek_official", default_model="test-model", request_timeout_seconds=12, system_prompt="", allowed_tools_json=["product.get_product_detail"], max_tool_rounds=1)
    credential = SimpleNamespace(credential_version=1, credential_id=1, credential_name="active", api_key="secret")
    runtime = AgentRuntime(session)
    provider_responses = [
        ({"tool_calls": [{"id": "detail-1", "function": {"name": "product.get_product_detail", "arguments": '{"product_id":"clash-v3"}'}}]}, {}, 200, None, utc_now(), 1),
        ({"content": "Wilson Clash V3 这款我现在只查到商品名。"}, {}, 200, None, utc_now(), 1),
    ]

    async def get_settings(_self): return settings
    async def resolve(_session, _settings): return credential, None
    async def conversation(*_args): return SimpleNamespace(id=200)
    async def provider(*_args, **_kwargs):
        return provider_responses.pop(0)
    async def detail(_product_id):
        return ProductOut(id="clash-v3", title="Wilson Clash V3 100", brand="Wilson", category_path="球拍/网球拍", availability_state="recorded")

    monkeypatch.setattr(runtime_module.AgentGlobalSettingsService, "get_or_create", get_settings)
    monkeypatch.setattr(runtime_module, "resolve_active_agent_credential", resolve)
    monkeypatch.setattr(runtime_module, "AgentConversationLock", _Lock)
    monkeypatch.setattr(runtime, "_conversation", conversation)
    monkeypatch.setattr(runtime, "_call_provider", provider)
    monkeypatch.setattr(runtime.product_service, "product", detail)
    runtime._product_service_explicit = True

    result = await runtime.generate(cookie_id="debug:1", chat_id="chat", buyer_id=None, item_id="item-1", source_message_id="debug:follow-up", content="V3 呢", force=True, debug=True)

    assert result.status == "generated"
    assert result.reply_text == "Wilson Clash V3 这款我现在只查到商品名。"
    assert result.tool_call_count == 1

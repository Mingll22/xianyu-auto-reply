from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.chat_new import im_client as im_client_module
from app.api.routes import chat_new as chat_new_routes
from app.services.chat_new.im_client import (
    GoofishImClient,
    ImManualVerificationRequiredError,
    ImTokenRejectedError,
)
from app.services.chat_new.im_session_manager import (
    CONNECT_FAILURE_COOLDOWN_SECONDS,
    ImSessionManager,
)
from common.utils.goofish_browser_identity import (
    browser_user_agent,
    dingtalk_user_agent,
    sec_ch_ua,
)
from common.models.user import UserRole


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


def test_connect_route_exposes_manual_verification_context(monkeypatch):
    manager = SimpleNamespace(
        get_or_connect=AsyncMock(
            side_effect=ImManualVerificationRequiredError("需要交互验证")
        ),
        get_connect_failure_context=lambda _account_id: {
            "connector_error_code": "connector_requires_manual_verification",
            "retry_after_seconds": 42,
        },
    )
    monkeypatch.setattr(chat_new_routes, "get_im_session_manager", lambda: manager)
    db = SimpleNamespace(
        execute=AsyncMock(return_value=_ScalarResult(SimpleNamespace()))
    )
    user = SimpleNamespace(id=7, role=UserRole.MEMBER)

    response = asyncio.run(
        chat_new_routes.connect_account("account-1", current_user=user, db=db)
    )

    assert response == {
        "success": False,
        "message": "平台要求安全验证，请先完成账号验证，请等待 42 秒后重试",
        "connector_error_code": "connector_requires_manual_verification",
        "retry_after_seconds": 42,
    }


def test_connect_route_exposes_session_expired_without_retry_hint(monkeypatch):
    manager = SimpleNamespace(
        get_or_connect=AsyncMock(side_effect=RuntimeError("session expired")),
        get_connect_failure_context=lambda _account_id: {
            "connector_error_code": "connector_session_expired",
        },
    )
    monkeypatch.setattr(chat_new_routes, "get_im_session_manager", lambda: manager)
    db = SimpleNamespace(
        execute=AsyncMock(return_value=_ScalarResult(SimpleNamespace()))
    )
    user = SimpleNamespace(id=7, role=UserRole.MEMBER)

    response = asyncio.run(
        chat_new_routes.connect_account("account-1", current_user=user, db=db)
    )

    assert response == {
        "success": False,
        "message": "账号登录状态已过期，请在账号管理中重新登录后再连接",
        "connector_error_code": "connector_session_expired",
    }


def test_register_fails_closed_when_server_rejects_token():
    client = GoofishImClient("account-1", "unb=1")
    client.token = "redacted-token"
    client._send_and_wait = AsyncMock(
        return_value={
            "code": 401,
            "body": {"code": "4000001", "reason": "token is not found"},
        }
    )
    client._send_raw = AsyncMock()

    async def exercise():
        with pytest.raises(ImTokenRejectedError, match="token is not found"):
            await client._register()

    asyncio.run(exercise())

    client._send_raw.assert_not_awaited()


def test_session_manager_cools_down_repeated_failed_connects(monkeypatch):
    manager = ImSessionManager()
    monkeypatch.setattr(
        manager,
        "_get_account_auth_context",
        AsyncMock(return_value=("unb=1", "generation-1")),
    )
    connect = AsyncMock(return_value=False)
    monkeypatch.setattr(GoofishImClient, "connect", connect)

    async def exercise():
        with pytest.raises(Exception, match="IM连接失败"):
            await manager.get_or_connect("account-1")
        with pytest.raises(RuntimeError, match="秒后重试"):
            await manager.get_or_connect("account-1")

    asyncio.run(exercise())

    assert connect.await_count == 1
    assert CONNECT_FAILURE_COOLDOWN_SECONDS >= 30


def test_heartbeat_failure_marks_connection_lost_and_notifies_once(monkeypatch):
    client = GoofishImClient("account-1", "unb=1")
    client._connected = True
    client._registered = True
    client._send_raw = AsyncMock(side_effect=RuntimeError("socket closed"))

    class FakeWebSocket:
        closed = False

        async def close(self):
            self.closed = True

    client._ws = FakeWebSocket()
    callback = AsyncMock()
    client.add_connection_lost_callback(callback)
    monkeypatch.setattr(
        "app.services.chat_new.im_client.HEARTBEAT_INTERVAL", 0
    )

    async def exercise():
        await client._heartbeat_loop()
        await client._mark_connection_lost("receive_loop_closed")

    asyncio.run(exercise())

    callback.assert_awaited_once_with("heartbeat_failed")
    assert client._ws.closed is True
    assert client._connected is False
    assert client._registered is False


def test_session_manager_reconnects_a_desired_account_once(monkeypatch):
    manager = ImSessionManager()
    client = GoofishImClient("account-1", "unb=1")
    manager.clients["account-1"] = client
    manager._desired_accounts.add("account-1")
    get_or_connect = AsyncMock(return_value=client)
    monkeypatch.setattr(manager, "get_or_connect", get_or_connect)
    monkeypatch.setattr(
        "app.services.chat_new.im_session_manager.RECONNECT_INITIAL_DELAY_SECONDS",
        0,
    )

    async def exercise():
        manager._schedule_reconnect("account-1", client, "receive_loop_closed")
        task = manager._reconnect_tasks["account-1"]
        await task

    asyncio.run(exercise())

    get_or_connect.assert_awaited_once_with("account-1", allow_captcha=False)


def test_session_manager_stops_auto_retry_when_platform_requires_verification(
    monkeypatch,
):
    manager = ImSessionManager()
    client = GoofishImClient("account-1", "unb=1")
    manager.clients["account-1"] = client
    manager._desired_accounts.add("account-1")
    get_or_connect = AsyncMock(
        side_effect=ImManualVerificationRequiredError("需要交互验证")
    )
    monkeypatch.setattr(manager, "get_or_connect", get_or_connect)
    monkeypatch.setattr(
        "app.services.chat_new.im_session_manager.RECONNECT_INITIAL_DELAY_SECONDS",
        0,
    )

    async def exercise():
        manager._schedule_reconnect("account-1", client, "heartbeat_failed")
        task = manager._reconnect_tasks["account-1"]
        await task

    asyncio.run(exercise())

    get_or_connect.assert_awaited_once_with("account-1", allow_captcha=False)


def test_session_manager_reports_manual_verification_and_cools_down(monkeypatch):
    manager = ImSessionManager()
    monkeypatch.setattr(
        manager,
        "_get_account_auth_context",
        AsyncMock(return_value=("unb=1", "generation-1")),
    )

    connect = AsyncMock(return_value=False)
    monkeypatch.setattr(GoofishImClient, "connect", connect)
    monkeypatch.setattr(
        GoofishImClient,
        "requires_manual_verification",
        property(lambda _client: True),
    )

    async def exercise():
        with pytest.raises(
            ImManualVerificationRequiredError, match="自动重试已暂停"
        ):
            await manager.get_or_connect("account-1")
        with pytest.raises(
            ImManualVerificationRequiredError, match="等待 .* 秒再连接"
        ):
            await manager.get_or_connect("account-1")

    asyncio.run(exercise())

    assert connect.await_count == 1


def test_background_connect_stays_paused_after_manual_verification_cooldown(monkeypatch):
    manager = ImSessionManager()
    monkeypatch.setattr(
        manager,
        "_get_account_auth_context",
        AsyncMock(return_value=("unb=1", "generation-1")),
    )
    connect = AsyncMock(return_value=False)
    monkeypatch.setattr(GoofishImClient, "connect", connect)
    monkeypatch.setattr(
        GoofishImClient,
        "requires_manual_verification",
        property(lambda _client: True),
    )

    async def exercise():
        with pytest.raises(ImManualVerificationRequiredError):
            await manager.get_or_connect("account-1", allow_captcha=False)

        manager._connect_failures["account-1"] = 0.0
        monkeypatch.setattr(
            "app.services.chat_new.im_session_manager.time.monotonic",
            lambda: CONNECT_FAILURE_COOLDOWN_SECONDS + 10,
        )
        with pytest.raises(
            ImManualVerificationRequiredError, match="后台自动重试已暂停"
        ):
            await manager.get_or_connect("account-1", allow_captcha=False)

        with pytest.raises(ImManualVerificationRequiredError):
            await manager.get_or_connect("account-1", allow_captcha=True)

    asyncio.run(exercise())

    assert connect.await_count == 2


def test_session_manager_reopens_after_trusted_credential_rotation(monkeypatch):
    manager = ImSessionManager()
    auth_context = AsyncMock(
        side_effect=[
            ("unb=1; old=1", "generation-1"),
            ("unb=1; new=1", "generation-2"),
        ]
    )
    monkeypatch.setattr(manager, "_get_account_auth_context", auth_context)
    connect = AsyncMock(side_effect=[False, True])
    monkeypatch.setattr(GoofishImClient, "connect", connect)
    monkeypatch.setattr(
        GoofishImClient,
        "last_connect_error_code",
        property(lambda _client: "connector_session_expired"),
    )

    async def exercise():
        with pytest.raises(Exception, match="IM连接失败"):
            await manager.get_or_connect("account-1")
        assert manager.get_connect_failure_context("account-1") == {
            "connector_error_code": "connector_session_expired",
        }

        client = await manager.get_or_connect("account-1")
        return client

    client = asyncio.run(exercise())

    assert connect.await_count == 2
    assert client.cookies_str == "unb=1; new=1"
    assert manager.get_connect_failure_context("account-1") is None


def test_token_api_session_expired_is_not_generic_or_captcha(monkeypatch):
    client = GoofishImClient("account-1", "unb=1; _m_h5_tk=token_suffix")
    client._solve_captcha_via_websocket = AsyncMock(return_value=True)

    class FakeResponse:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def json(self, content_type=None):
            return {
                "ret": ["FAIL_SYS_SESSION_EXPIRED::Session过期"],
                "data": {},
            }

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def post(self, *_args, **_kwargs):
            return FakeResponse()

    monkeypatch.setattr(im_client_module.aiohttp, "ClientSession", FakeSession)
    monkeypatch.setattr(
        im_client_module, "extract_cookies_from_response", lambda _response: {}
    )

    token = asyncio.run(client._fetch_im_token_from_api())

    assert token == ""
    assert client.last_connect_error_code == "connector_session_expired"
    assert client.requires_manual_verification is False
    client._solve_captcha_via_websocket.assert_not_awaited()


def test_background_token_refresh_does_not_launch_captcha_browser(monkeypatch):
    client = GoofishImClient("account-1", "unb=1; _m_h5_tk=token_suffix")
    client._solve_captcha_via_websocket = AsyncMock(return_value=True)

    class FakeResponse:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def json(self, content_type=None):
            return {
                "ret": ["FAIL_SYS_USER_VALIDATE::需要验证"],
                "data": {"url": "https://example.invalid/punish"},
            }

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def post(self, *_args, **_kwargs):
            return FakeResponse()

    monkeypatch.setattr(im_client_module.aiohttp, "ClientSession", FakeSession)
    monkeypatch.setattr(
        im_client_module, "extract_cookies_from_response", lambda _response: {}
    )

    token = asyncio.run(
        client._fetch_im_token_from_api(allow_captcha=False)
    )

    assert token == ""
    assert client.requires_manual_verification is True
    client._solve_captcha_via_websocket.assert_not_awaited()


def test_goofish_request_identity_has_one_chrome_major(monkeypatch):
    monkeypatch.setenv("GOOFISH_CHROME_MAJOR", "149")

    assert "Chrome/149.0.0.0" in browser_user_agent()
    assert '"Google Chrome";v="149"' in sec_ch_ua()
    assert "Browser(Chrome/149.0.0.0)" in dingtalk_user_agent()


def test_goofish_request_identity_rejects_invalid_major(monkeypatch):
    monkeypatch.setenv("GOOFISH_CHROME_MAJOR", "not-a-version")

    assert "Chrome/150.0.0.0" in browser_user_agent()

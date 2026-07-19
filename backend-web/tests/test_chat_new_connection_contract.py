from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.services.chat_new.im_client import GoofishImClient, ImTokenRejectedError
from app.services.chat_new.im_session_manager import (
    CONNECT_FAILURE_COOLDOWN_SECONDS,
    ImSessionManager,
)
from common.utils.goofish_browser_identity import (
    browser_user_agent,
    dingtalk_user_agent,
    sec_ch_ua,
)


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
        manager, "_get_account_cookie", AsyncMock(return_value="unb=1")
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


def test_goofish_request_identity_has_one_chrome_major(monkeypatch):
    monkeypatch.setenv("GOOFISH_CHROME_MAJOR", "150")

    assert "Chrome/150.0.0.0" in browser_user_agent()
    assert '"Google Chrome";v="150"' in sec_ch_ua()
    assert "Browser(Chrome/150.0.0.0)" in dingtalk_user_agent()


def test_goofish_request_identity_rejects_invalid_major(monkeypatch):
    monkeypatch.setenv("GOOFISH_CHROME_MAJOR", "not-a-version")

    assert "Chrome/150.0.0.0" in browser_user_agent()

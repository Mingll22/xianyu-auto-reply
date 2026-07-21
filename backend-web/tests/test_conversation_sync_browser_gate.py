from unittest.mock import AsyncMock, patch

import pytest

from app.services.conversation_sync_provider import GoofishConversationSyncProvider


@pytest.mark.asyncio
async def test_scheduled_read_only_sync_never_launches_captcha_browser():
    client = object()
    manager = AsyncMock()
    manager.get_or_connect.return_value = client

    with patch(
        "app.services.conversation_sync_provider.get_im_session_manager",
        return_value=manager,
    ):
        resolved = await GoofishConversationSyncProvider("account-1")._client()

    assert resolved is client
    manager.get_or_connect.assert_awaited_once_with(
        "account-1",
        allow_captcha=False,
    )

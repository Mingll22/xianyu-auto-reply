from types import SimpleNamespace

import pytest

from app.services import account_import_service as import_module
from app.services.account_import_service import AccountImportService
from common.utils.cookie_refresh import (
    COOKIE_REFRESH_SNAPSHOT_KEY,
    get_account_credential_generation,
)


class _ScalarResult:
    def __init__(self, value):
        self.value = value

    def scalars(self):
        return self

    def first(self):
        return self.value


class _Session:
    def __init__(self, existing):
        self.existing = existing

    async def execute(self, _statement):
        return _ScalarResult(self.existing)

    def add(self, _value):
        return None

    async def flush(self):
        return None

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_supported_cookie_import_rotates_im_credential_generation(monkeypatch):
    previous_generation = "old-generation"
    account = SimpleNamespace(
        id=7,
        cookie="old-cookie",
        metadata_json={
            "credential_generation": previous_generation,
            COOKIE_REFRESH_SNAPSHOT_KEY: [{"name": "old"}],
        },
        status="active",
        remark=None,
        username=None,
        login_password=None,
        pause_duration=10,
        message_expire_time=3600,
        show_browser=False,
        proxy_type="none",
        proxy_host=None,
        proxy_port=None,
        proxy_user=None,
        proxy_pass=None,
        disable_reason=None,
    )
    session = _Session(account)
    service = AccountImportService(session, owner_id=1)
    monkeypatch.setattr(
        import_module,
        "_read_sheet_rows",
        lambda _wb, _sheet: [{"账号ID": "account-1", "Cookie": "new-cookie"}],
    )

    await service._import_accounts_basic(object(), enable_all=False)

    generation = get_account_credential_generation(account.metadata_json)
    assert account.cookie == "new-cookie"
    assert generation and generation != previous_generation
    assert COOKIE_REFRESH_SNAPSHOT_KEY not in account.metadata_json

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from app.services import account_service as account_service_module
from app.services.account_service import AccountService


class _ScalarResult:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return self

    def all(self):
        return list(self.values)


class _Session:
    def __init__(self, results):
        self.results = list(results)
        self.added = []
        self.committed = False

    async def execute(self, _statement):
        return _ScalarResult(self.results.pop(0))

    def add(self, value):
        self.added.append(value)

    async def commit(self):
        self.committed = True


class _RacingSession(_Session):
    def __init__(self, results):
        super().__init__(results)
        self.commit_count = 0
        self.rolled_back = False

    async def commit(self):
        self.commit_count += 1
        if self.commit_count == 1:
            raise IntegrityError("INSERT", {}, RuntimeError("duplicate identity"))
        self.committed = True

    async def rollback(self):
        self.rolled_back = True


@pytest.mark.asyncio
async def test_qr_upsert_reuses_legacy_account_whose_unb_only_exists_in_cookie():
    account = SimpleNamespace(
        account_id="cuihua",
        cookie="cookie2=old; unb=2219651611699; tracknick=cuihua",
        unb=None,
        metadata_json=None,
        status="active",
        disable_reason=None,
        login_method="manual",
        last_login_at=None,
        updated_at=None,
    )
    session = _Session([[], [account]])

    updated, created = await AccountService(session).upsert_account_from_qr(
        owner_id=2,
        cookies="cookie2=new; unb=2219651611699; tracknick=cuihua",
        unb="2219651611699",
    )

    assert updated is account
    assert created is False
    assert account.account_id == "cuihua"
    assert account.unb == "2219651611699"
    assert account.login_method == "qr_scan"
    assert account.cookie.startswith("cookie2=new")
    assert account.metadata_json["credential_generation"]
    assert session.committed is True


@pytest.mark.asyncio
async def test_legacy_unb_matching_uses_cookie_field_not_substring():
    account = SimpleNamespace(
        cookie="cookie2=2219651611699; unb=other-account",
        unb=None,
    )
    session = _Session([[], [account]])

    matched = await AccountService(session).get_account_by_unb(2, "2219651611699")

    assert matched is None


@pytest.mark.asyncio
async def test_legacy_unb_matching_rejects_ambiguous_accounts():
    accounts = [
        SimpleNamespace(cookie="unb=2219651611699; cookie2=one", unb=None),
        SimpleNamespace(cookie="cookie2=two; unb=2219651611699", unb=""),
    ]
    session = _Session([[], accounts])

    with pytest.raises(ValueError, match="多个 Cookie"):
        await AccountService(session).get_account_by_unb(2, "2219651611699")


@pytest.mark.asyncio
async def test_concurrent_qr_upsert_recovers_winning_platform_identity(monkeypatch):
    async def _allow_account(_self, _owner_id):
        return None

    monkeypatch.setattr(
        account_service_module.AccountLimitService,
        "ensure_can_add_account",
        _allow_account,
    )
    winner = SimpleNamespace(
        account_id="cuihua",
        cookie="old",
        unb="2219651611699",
        metadata_json=None,
        status="active",
        disable_reason=None,
        login_method="manual",
        last_login_at=None,
        updated_at=None,
    )
    # Initial direct/legacy lookup, account_id allocation, then post-conflict lookup.
    session = _RacingSession([[], [], [], [winner]])

    account, created = await AccountService(session).upsert_account_from_qr(
        owner_id=2,
        cookies="cookie2=new; unb=2219651611699",
        unb="2219651611699",
    )

    assert account is winner
    assert created is False
    assert winner.account_id == "cuihua"
    assert winner.cookie.startswith("cookie2=new")
    assert session.rolled_back is True
    assert session.committed is True

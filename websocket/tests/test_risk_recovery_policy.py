import asyncio
import time

from common.services.captcha.concurrency import (
    BrowserTaskTimeoutError,
    account_browser_lock_manager,
    get_browser_stats,
    run_isolated_browser_task,
)
from app.services.xianyu.cookie_manager import CookieManager
from app.services.xianyu.cookie_token_manager import CookieTokenManager
from app.services.xianyu.risk_recovery import RiskRecoveryPolicy, x5_cookie_changes


def test_x5_cookie_changes_requires_a_new_or_changed_x5_value():
    assert x5_cookie_changes({"x5sec": "old"}, {"x5sec": "old", "other": "value"}) == []
    assert x5_cookie_changes({"x5sec": "old"}, {"x5sec": "new"}) == ["x5sec"]
    assert x5_cookie_changes({}, {"x5sectag": "new"}) == ["x5sectag"]


def test_risk_recovery_policy_exponentially_cools_down_and_resets_for_new_credentials():
    policy = RiskRecoveryPolicy(base_delay_seconds=10, max_delay_seconds=30, max_failures=3, jitter_ratio=0)

    assert policy.can_attempt(now=0, credential_fingerprint="v1")
    assert policy.register_failure(now=0, credential_fingerprint="v1") == 10
    assert not policy.can_attempt(now=9, credential_fingerprint="v1")
    assert policy.can_attempt(now=10, credential_fingerprint="v1")

    assert policy.register_failure(now=10, credential_fingerprint="v1") == 20
    assert policy.register_failure(now=30, credential_fingerprint="v1") == 30
    assert policy.status(now=30, credential_fingerprint="v1") == "authentication_required"
    assert not policy.can_attempt(now=60, credential_fingerprint="v1")
    assert policy.status(now=60, credential_fingerprint="v1") == "authentication_required"
    assert policy.can_attempt(now=30, credential_fingerprint="v2")
    assert policy.failure_count == 0


class _Parent:
    cookie_id = "account-1"
    cookies = {"x5sec": "old"}
    cookies_str = "x5sec=old"
    current_token = None
    last_token_refresh_time = 0
    last_token_refresh_status = "not_started"
    device_id = "device"
    myid = ""
    user_id = 1
    max_captcha_verification_count = 3
    last_message_received_time = 0
    message_cookie_refresh_cooldown = 0
    restarted_in_browser_refresh = False

    @staticmethod
    def _safe_str(value):
        return str(value)

    async def send_token_refresh_notification(self, **_kwargs):
        return None

    async def restart_instance(self, _reason=None):
        return None


class _RiskLog:
    def __init__(self):
        self.additions = []
        self.updates = []

    def add_risk_control_log(self, **kwargs):
        self.additions.append(kwargs)
        return 1

    def update_risk_control_log(self, **kwargs):
        self.updates.append(kwargs)


def test_visual_completion_with_unchanged_x5_is_recorded_as_not_cleared(monkeypatch):
    import common.db.compat as compat
    from app.services.xianyu import cookie_token_manager

    parent = _Parent()
    manager = CookieTokenManager(parent)
    risk_log = _RiskLog()
    monkeypatch.setattr(compat, "db_manager", risk_log)

    async def fake_browser_task(*_args, **_kwargs):
        return True, {"x5sec": "old"}, "playwright"

    async def fake_remote_config():
        return None

    monkeypatch.setattr(cookie_token_manager, "run_isolated_browser_task", fake_browser_task)
    monkeypatch.setattr(manager, "_load_remote_captcha_config", fake_remote_config)

    result = asyncio.run(manager.handle_captcha_verification({"data": {"url": "https://example.invalid/punish"}}))

    assert result is None
    assert "example.invalid" not in risk_log.additions[0]["event_description"]
    assert risk_log.updates[-1]["processing_status"] == "failed"
    assert "未变化" in risk_log.updates[-1]["processing_result"]


def test_browser_task_timeout_is_recorded_as_a_final_timed_out_risk_log(monkeypatch):
    import common.db.compat as compat
    from app.services.xianyu import cookie_token_manager

    manager = CookieTokenManager(_Parent())
    risk_log = _RiskLog()
    monkeypatch.setattr(compat, "db_manager", risk_log)

    async def timed_out_browser_task(*_args, **_kwargs):
        raise BrowserTaskTimeoutError

    async def fake_remote_config():
        return None

    monkeypatch.setattr(cookie_token_manager, "run_isolated_browser_task", timed_out_browser_task)
    monkeypatch.setattr(manager, "_load_remote_captcha_config", fake_remote_config)

    assert asyncio.run(manager.handle_captcha_verification({"data": {"url": "https://example.invalid/punish"}})) is None
    assert risk_log.updates[-1]["processing_status"] == "timed_out"


def test_risk_log_stays_processing_until_token_validation_is_settled(monkeypatch):
    import common.db.compat as compat

    manager = CookieTokenManager(_Parent())
    risk_log = _RiskLog()
    monkeypatch.setattr(compat, "db_manager", risk_log)

    manager._pending_risk_log_id = 1
    manager._settle_pending_risk_log("success", "Token 验证成功，风控已解除并取得有效 IM Token")

    assert risk_log.updates == [{
        "log_id": 1,
        "processing_status": "success",
        "processing_result": "Token 验证成功，风控已解除并取得有效 IM Token",
    }]
    assert manager._pending_risk_log_id is None


def test_connection_stats_projects_risk_cooldown_and_manual_authentication():
    class _Instance:
        def __init__(self, state, cooldown=0, recovery="ready"):
            self.connection_manager = None
            self.risk_cooldown_until = cooldown
            self.risk_failure_count = 3
            self.risk_recovery_state = recovery

    manager = CookieManager.__new__(CookieManager)
    manager.instances = {
        "cooling": _Instance("disconnected", cooldown=time.time() + 60),
        "manual": _Instance("disconnected", recovery="authentication_required"),
    }

    stats = manager.get_connection_stats()
    assert stats["account_states"]["cooling"]["state"] == "risk_cooldown"
    assert stats["account_states"]["manual"]["state"] == "authentication_required"
    assert not stats["connected_account_ids"]

    manager.tasks = {"manual": type("_Task", (), {"done": lambda self: False})()}
    manager.instances = {"manual": manager.instances["manual"]}
    status = manager.get_task_status("manual")
    assert status["status"] == "authentication_required"
    assert status["connection_state"] == "authentication_required"


def test_isolated_browser_timeout_terminates_the_worker_process():
    started = time.monotonic()
    try:
        asyncio.run(run_isolated_browser_task(time.sleep, 5, timeout=0.15, account_id="test-account"))
    except BrowserTaskTimeoutError:
        pass
    else:
        raise AssertionError("expected isolated browser task timeout")
    assert time.monotonic() - started < 2
    assert get_browser_stats()["active_count"] == 0
    assert account_browser_lock_manager.acquire("test-account", timeout=0)
    account_browser_lock_manager.release("test-account")

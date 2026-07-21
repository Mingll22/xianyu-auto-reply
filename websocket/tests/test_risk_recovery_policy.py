import asyncio
import inspect
import time

from loguru import logger

from common.services.captcha.concurrency import (
    BrowserTaskTimeoutError,
    account_browser_lock_manager,
    get_browser_stats,
    run_isolated_browser_task,
)
from common.services.captcha.slider_stealth import PlaywrightSliderService
from common.services.captcha.verification_checker import VerificationChecker
from common.utils.cookie_refresh import (
    COOKIE_REFRESH_SNAPSHOT_KEY,
    get_account_credential_generation,
    mark_account_reauthenticated,
)
from app.services.xianyu.cookie_manager import CookieManager
from app.services.xianyu.cookie_token_manager import CookieTokenManager
from app.services.xianyu.risk_recovery import RiskRecoveryPolicy, x5_cookie_changes


def test_x5_cookie_changes_requires_a_new_or_changed_x5_value():
    assert x5_cookie_changes({"x5sec": "old"}, {"x5sec": "old", "other": "value"}) == []
    assert x5_cookie_changes({"x5sec": "old"}, {"x5sec": "new"}) == ["x5sec"]
    assert x5_cookie_changes({}, {"x5sectag": "new"}) == ["x5sectag"]


def test_reauthentication_generation_is_unique_even_within_the_same_second():
    first = mark_account_reauthenticated(
        {"keep": "value", COOKIE_REFRESH_SNAPSHOT_KEY: [{"name": "old"}]}
    )
    second = mark_account_reauthenticated(first)

    assert get_account_credential_generation(first)
    assert get_account_credential_generation(second)
    assert get_account_credential_generation(first) != get_account_credential_generation(second)
    assert COOKIE_REFRESH_SNAPSHOT_KEY not in first
    assert second["keep"] == "value"


def test_playwright_challenge_context_receives_current_backend_cookies():
    class _Context:
        def __init__(self):
            self.added = []
            self.cleared = []

        def clear_cookies(self, **filters):
            self.cleared.append(filters)

        def add_cookies(self, cookies):
            self.added.extend(cookies)

    slider = PlaywrightSliderService.__new__(PlaywrightSliderService)
    slider.pure_user_id = "account-1"
    slider.context = _Context()

    messages = []
    sink_id = logger.add(lambda message: messages.append(str(message)))
    try:
        slider._inject_cookies_from_string(
            "unb=account-1; x5secdata=challenge-current; __Host-unsafe=skip-me"
        )
    finally:
        logger.remove(sink_id)

    assert slider.context.added == [
        {
            "name": "unb",
            "value": "account-1",
            "domain": ".goofish.com",
            "path": "/",
            "secure": True,
        },
        {
            "name": "x5secdata",
            "value": "challenge-current",
            "domain": ".goofish.com",
            "path": "/",
            "secure": True,
        },
    ]
    assert len(slider.context.cleared) == 1
    assert slider.context.cleared[0]["name"].match("unb")
    assert slider.context.cleared[0]["name"].match("x5secdata")
    assert not slider.context.cleared[0]["name"].match("__Host-unsafe")
    assert slider.context.cleared[0]["domain"].match(".goofish.com")
    assert "challenge-current" not in "".join(messages)
    assert "skip-me" not in "".join(messages)


def test_slider_and_verification_logs_redact_cookie_and_challenge_url(monkeypatch):
    class _VerificationState:
        def set_pre_x5sec(self, _value):
            return None

        def set_cookies_reader(self, _reader):
            return None

    slider = PlaywrightSliderService.__new__(PlaywrightSliderService)
    slider.pure_user_id = "account-1"
    slider._read_x5sec_value = lambda: "x5-cookie-secret"
    slider._read_all_cookies_dict = lambda: {}
    slider.verification_checker = _VerificationState()

    page = type("_Page", (), {"url": "https://example.invalid/punish?x5secdata=url-secret"})()
    checker = VerificationChecker(page, "account-1")
    checker.set_cookies_reader(lambda: {})
    monkeypatch.setattr("common.services.captcha.verification_checker.time.sleep", lambda _seconds: None)

    messages = []
    sink_id = logger.add(lambda message: messages.append(str(message)))
    try:
        assert slider.solve_slider(max_retries=0) is False
        assert checker._confirm_success_after_visual(max_confirm_wait=1) is False
    finally:
        logger.remove(sink_id)

    rendered = "".join(messages)
    assert "x5-cookie-secret" not in rendered
    assert "url-secret" not in rendered
    assert "str(e)" not in inspect.getsource(PlaywrightSliderService.run)


def test_slider_orchestrator_forwards_current_cookies_to_primary_browser(monkeypatch):
    from common.services.captcha import orchestrator

    captured = {}

    def fake_primary(*_args, existing_cookies_str="", **_kwargs):
        captured["cookies"] = existing_cookies_str
        return True, {"x5sec": "new"}

    monkeypatch.setattr(orchestrator, "run_slider_verification", fake_primary)
    monkeypatch.setattr(orchestrator, "_real_mouse_enabled", lambda: False)

    result = orchestrator.run_slider_verification_with_fallback(
        "account-1",
        "https://example.invalid/punish",
        existing_cookies_str="unb=account-1; x5secdata=challenge-current",
    )

    assert result == (True, {"x5sec": "new"}, "playwright")
    assert captured["cookies"] == "unb=account-1; x5secdata=challenge-current"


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


def test_failed_token_response_cookie_rotation_does_not_reset_failure_budget():
    parent = _Parent()
    parent.cookies = {"unb": "account-1", "_m_h5_tk": "old"}
    parent.cookies_str = "unb=account-1; _m_h5_tk=old"
    manager = CookieTokenManager(parent)
    manager._observe_credential_generation("2026-07-15T20:00:00+08:00")
    fingerprint = manager._credential_fingerprint()

    manager._risk_recovery.register_failure(now=0, credential_fingerprint=fingerprint)
    parent.cookies = {"unb": "account-1", "_m_h5_tk": "new", "x5secdata": "challenge-new"}
    parent.cookies_str = "unb=account-1; _m_h5_tk=new; x5secdata=challenge-new"
    manager._risk_recovery.register_failure(
        now=1,
        credential_fingerprint=manager._credential_fingerprint(),
    )

    assert manager._credential_fingerprint() == fingerprint
    assert manager._risk_recovery.failure_count == 2


def test_missing_login_generation_keeps_worker_fingerprint_frozen():
    parent = _Parent()
    parent.cookies = {"unb": "legacy-account", "_m_h5_tk": "old"}
    parent.cookies_str = "unb=legacy-account; _m_h5_tk=old"
    manager = CookieTokenManager(parent)
    fingerprint = manager._credential_fingerprint()
    assert not manager._observe_credential_generation(None)

    manager._risk_recovery.register_failure(now=0, credential_fingerprint=fingerprint)
    parent.cookies = {"unb": "legacy-account", "_m_h5_tk": "new"}
    parent.cookies_str = "unb=legacy-account; _m_h5_tk=new"
    manager._risk_recovery.register_failure(
        now=1,
        credential_fingerprint=manager._credential_fingerprint(),
    )

    assert manager._credential_fingerprint() == fingerprint
    assert manager._risk_recovery.failure_count == 2


def test_token_manager_never_projects_exception_text_to_logs_or_notifications():
    parent = _Parent()
    parent.cookies = {"unb": "account-1"}
    parent.cookies_str = "unb=account-1"
    parent._safe_str = lambda value: str(value)
    manager = CookieTokenManager(parent)

    secret = "x5secdata=url-secret; Cookie=session-secret"
    assert manager._safe_str(RuntimeError(secret)) == "RuntimeError"


def test_token_request_headers_share_canonical_browser_identity(monkeypatch):
    monkeypatch.setenv("GOOFISH_CHROME_MAJOR", "149")

    headers = CookieTokenManager._build_token_request_headers(
        "unb=account-1;\r\n_m_h5_tk=redacted"
    )

    assert "Chrome/149.0.0.0" in headers["user-agent"]
    assert '"Google Chrome";v="149"' in headers["sec-ch-ua"]
    assert "139" not in headers["user-agent"]
    assert "139" not in headers["sec-ch-ua"]
    assert "\r" not in headers["cookie"]
    assert "\n" not in headers["cookie"]


def test_successful_login_generation_change_rearms_risk_recovery():
    parent = _Parent()
    parent.cookies = {"unb": "account-1"}
    parent.cookies_str = "unb=account-1"
    manager = CookieTokenManager(parent)
    manager._observe_credential_generation("2026-07-15T20:00:00+08:00")
    original_fingerprint = manager._credential_fingerprint()
    manager._risk_recovery.register_failure(
        now=0,
        credential_fingerprint=original_fingerprint,
    )

    assert manager._observe_credential_generation("2026-07-15T21:00:00+08:00")
    assert manager._credential_fingerprint() != original_fingerprint
    assert manager._risk_recovery.failure_count == 0
    assert parent.risk_recovery_state == "ready"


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

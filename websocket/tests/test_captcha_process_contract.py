from __future__ import annotations

import inspect
import pickle
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.api.routes.internal import _run_remote_captcha_solve_worker
from common.services.captcha import orchestrator
from common.services.captcha.browser_features import get_random_browser_features, get_stealth_script
from common.services.captcha.cookie_evidence import changed_x5sec_cookies
from common.services.captcha.runtime_config import parse_bool
from common.services.captcha.drissionpage_slider import DrissionPageSliderService
from common.services.captcha.slider_stealth import PlaywrightSliderService
from common.services.captcha.trajectory import TrajectoryGenerator


class CaptchaProcessContractTest(unittest.TestCase):
    def test_changed_x5sec_requires_this_attempt_to_issue_a_new_value(self):
        self.assertEqual(
            changed_x5sec_cookies(
                {"x5sec": "old"},
                {"x5sec": "old", "x5secdata": "new-challenge"},
            ),
            {},
        )
        self.assertEqual(
            changed_x5sec_cookies(
                {"x5sec": "old"},
                {"x5sec": "new", "unb": "must-not-cross-boundary"},
            ),
            {"x5sec": "new"},
        )

    def test_drissionpage_treats_punish_url_as_blocked_even_if_title_changed(self):
        service = DrissionPageSliderService.__new__(DrissionPageSliderService)
        service.page = SimpleNamespace(
            title="",
            url="https://h5api.m.goofish.com/punish?x5step=2",
        )
        self.assertTrue(service._detect_blocked())

    def test_drissionpage_baseline_comes_from_injected_cookie_snapshot(self):
        service = DrissionPageSliderService.__new__(DrissionPageSliderService)
        service.cookies = {"x5sec": "old"}
        self.assertEqual(
            changed_x5sec_cookies(dict(service.cookies), {"x5sec": "old"}),
            {},
        )

    def test_visible_manual_takeover_uses_only_changed_x5sec(self):
        service = PlaywrightSliderService.__new__(PlaywrightSliderService)
        service.headless = False
        service.context = object()
        service.page = SimpleNamespace(url="https://www.goofish.com/")
        service.pure_user_id = "account-1"
        cookie_reads = iter(
            [
                {"x5sec": "new", "unb": "account-1"},
            ]
        )
        service._read_all_cookies_dict = lambda: next(cookie_reads)

        with (
            patch("common.services.captcha.slider_stealth.time.time", return_value=0.0),
            patch("common.services.captcha.slider_stealth.time.monotonic", side_effect=[0.0, 0.0]),
        ):
            result = service._wait_for_manual_takeover(
                0.0,
                40,
                20,
                {"x5sec": "old", "unb": "account-1"},
            )

        self.assertEqual(result, {"x5sec": "new"})

    def test_remote_worker_entry_is_spawn_serializable(self):
        self.assertIsInstance(pickle.dumps(_run_remote_captcha_solve_worker), bytes)

    def test_stealth_script_preserves_native_fingerprints(self):
        script = get_stealth_script(get_random_browser_features())
        self.assertIn("delete Object.getPrototypeOf(navigator).webdriver", script)
        self.assertIn("Object.create(PluginArray.prototype)", script)
        self.assertIn("Object.create(Plugin.prototype)", script)
        self.assertNotIn("HTMLCanvasElement.prototype.toDataURL =", script)
        self.assertNotIn("AudioBuffer.prototype.getChannelData =", script)

    def test_slider_trajectory_is_dense_and_uses_only_trusted_mouse_input(self):
        trajectory = TrajectoryGenerator("account-1").generate_human_trajectory(258)
        self.assertGreaterEqual(len(trajectory), 36)
        self.assertLessEqual(len(trajectory), 52)
        self.assertAlmostEqual(trajectory[-1][0], 258)
        slide_source = inspect.getsource(PlaywrightSliderService._simulate_slide)
        self.assertNotIn("dispatchEvent", slide_source)
        self.assertNotIn("new MouseEvent", slide_source)

    def test_runtime_boolean_parser_is_fail_closed(self):
        self.assertTrue(parse_bool("true"))
        self.assertFalse(parse_bool("false", True))
        self.assertTrue(parse_bool("unexpected", True))

    def test_remote_worker_rebuilds_expired_url_provider_inside_child(self):
        captured = {}

        def fake_orchestrator(
            user_id,
            url,
            enable_learning,
            headless,
            browser_timeout,
            existing_cookies_str,
            url_provider,
            **kwargs,
        ):
            captured.update(
                account_id=user_id,
                url=url,
                enable_learning=enable_learning,
                headless=headless,
                browser_timeout=browser_timeout,
                existing_cookies_str=existing_cookies_str,
                fresh_url=url_provider(),
                weight_class=kwargs["weight_class"],
                use_external_wsl_chrome=kwargs["use_external_wsl_chrome"],
            )
            return False, None, "url_expired"

        with (
            patch(
                "app.services.captcha.slider_stealth.run_slider_verification_with_fallback",
                side_effect=fake_orchestrator,
            ),
            patch(
                "common.services.captcha.token_refetch.request_fresh_captcha_url",
                return_value={"token_ok": False, "fresh_url": "https://fresh.invalid/punish"},
            ) as refetch,
            patch(
                "common.utils.xianyu_utils.trans_cookies",
                return_value={"unb": "account-1"},
            ),
        ):
            result = _run_remote_captcha_solve_worker(
                "account-1",
                "https://expired.invalid/punish",
                40,
                "unb=account-1",
                "device-1",
                "remote_cookie",
                False,
                30.0,
            )

        self.assertEqual(result, (False, None, "url_expired"))
        self.assertEqual(captured["fresh_url"], "https://fresh.invalid/punish")
        self.assertEqual(captured["existing_cookies_str"], "unb=account-1")
        self.assertEqual(captured["weight_class"], "remote_cookie")
        self.assertEqual(captured["headless"], False)
        self.assertEqual(captured["use_external_wsl_chrome"], False)
        refetch.assert_called_once_with(
            "account-1",
            {"unb": "account-1"},
            "unb=account-1",
            "device-1",
        )

    def test_primary_success_skips_fallback(self):
        with (
            patch.object(orchestrator, "_real_mouse_enabled", return_value=False),
            patch.object(
                orchestrator,
                "run_slider_verification",
                return_value=(True, {"x5sec": "value"}),
            ),
            patch.object(orchestrator, "run_drissionpage_verification") as fallback,
        ):
            result = orchestrator.run_slider_verification_with_fallback(
                "account-1", "https://example.invalid/punish"
            )

        self.assertEqual(result, (True, {"x5sec": "value"}, "playwright"))
        fallback.assert_not_called()

    def test_external_wsl_chrome_is_authoritative_and_reports_engine(self):
        with (
            patch.object(orchestrator, "_real_mouse_enabled") as real_mouse,
            patch.object(orchestrator, "_call_remote_solve") as remote,
            patch.object(
                orchestrator,
                "run_slider_verification",
                return_value=(True, {"x5sec": "value"}),
            ) as primary,
            patch.object(orchestrator, "run_drissionpage_verification") as fallback,
        ):
            result = orchestrator.run_slider_verification_with_fallback(
                "account-1",
                "https://example.invalid/punish",
                remote_config={"url": "https://remote.invalid", "secret": "hidden"},
                use_external_wsl_chrome=True,
            )

        self.assertEqual(result, (True, {"x5sec": "value"}, "wsl_chrome"))
        self.assertTrue(primary.call_args.kwargs["use_external_wsl_chrome"])
        remote.assert_not_called()
        real_mouse.assert_not_called()
        fallback.assert_not_called()

    def test_external_wsl_chrome_failure_never_falls_back(self):
        with (
            patch.object(
                orchestrator,
                "run_slider_verification",
                return_value=(False, None),
            ),
            patch.object(orchestrator, "run_drissionpage_verification") as fallback,
        ):
            result = orchestrator.run_slider_verification_with_fallback(
                "account-1",
                "https://example.invalid/punish",
                use_external_wsl_chrome=True,
            )

        self.assertEqual(result, (False, None, "wsl_chrome"))
        fallback.assert_not_called()

    def test_external_wsl_chrome_cleanup_preserves_persistent_context(self):
        service = PlaywrightSliderService.__new__(PlaywrightSliderService)
        service.pure_user_id = "account-1"
        service._external_cdp_connected = True
        service._external_isolated_context = False
        service.cdp_session = None
        service.page = MagicMock()
        captcha_page = service.page
        service.context = MagicMock()
        persistent_context = service.context
        service.browser = MagicMock()
        browser_connection = service.browser
        service.playwright = MagicMock()
        playwright_runtime = service.playwright

        service._cleanup()

        captcha_page.close.assert_called_once_with()
        persistent_context.close.assert_not_called()
        browser_connection.close.assert_called_once_with()
        playwright_runtime.stop.assert_called_once_with()

    def test_external_wsl_chrome_cleanup_closes_isolated_account_context(self):
        service = PlaywrightSliderService.__new__(PlaywrightSliderService)
        service.pure_user_id = "account-1"
        service._external_cdp_connected = True
        service._external_isolated_context = True
        service.cdp_session = None
        service.page = MagicMock()
        service.context = MagicMock()
        isolated_context = service.context
        service.browser = MagicMock()
        service.playwright = MagicMock()

        service._cleanup()

        isolated_context.close.assert_called_once_with()

    def test_ten_primary_failures_reach_successful_drissionpage_fallback(self):
        with (
            patch.object(orchestrator, "_real_mouse_enabled", return_value=False),
            patch.object(orchestrator, "run_slider_verification", return_value=(False, None)),
            patch.object(orchestrator, "DRISSIONPAGE_AVAILABLE", True),
            patch.object(orchestrator, "_load_fallback_config", return_value=(True, True, 25)),
            patch.object(
                orchestrator,
                "run_drissionpage_verification",
                return_value=(True, {"x5sec": "value"}),
            ) as fallback,
        ):
            results = [
                orchestrator.run_slider_verification_with_fallback(
                    f"fallback-success-{iteration}",
                    "https://example.invalid/punish",
                )
                for iteration in range(10)
            ]

        self.assertEqual(results, [(True, {"x5sec": "value"}, "drissionpage")] * 10)
        self.assertEqual(fallback.call_count, 10)

    def test_drissionpage_fallback_failure_remains_failed(self):
        with (
            patch.object(orchestrator, "_real_mouse_enabled", return_value=False),
            patch.object(orchestrator, "run_slider_verification", return_value=(False, None)),
            patch.object(orchestrator, "DRISSIONPAGE_AVAILABLE", True),
            patch.object(orchestrator, "_load_fallback_config", return_value=(True, True, 25)),
            patch.object(
                orchestrator,
                "run_drissionpage_verification",
                return_value=(False, None),
            ),
        ):
            result = orchestrator.run_slider_verification_with_fallback(
                "fallback-failure", "https://example.invalid/punish"
            )

        self.assertEqual(result, (False, None, None))

    def test_challenge_only_cookie_never_counts_as_success(self):
        with (
            patch.object(orchestrator, "_real_mouse_enabled", return_value=False),
            patch.object(
                orchestrator,
                "run_slider_verification",
                return_value=(True, {"x5secdata": "challenge-only"}),
            ),
            patch.object(orchestrator, "DRISSIONPAGE_AVAILABLE", False),
        ):
            result = orchestrator.run_slider_verification_with_fallback(
                "challenge-only", "https://example.invalid/punish"
            )

        self.assertEqual(result, (False, None, None))

    def test_playwright_service_has_no_cross_thread_kill_timer(self):
        source = inspect.getsource(PlaywrightSliderService.run)
        self.assertNotIn("threading.Timer", source)
        self.assertFalse(hasattr(PlaywrightSliderService, "_kill_browser_processes"))


if __name__ == "__main__":
    unittest.main()

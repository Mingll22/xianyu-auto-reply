import unittest

from common.services.captcha.slider_stealth import PlaywrightSliderService


class _Context:
    def __init__(self, unb=None):
        self.unb = unb
        self.closed = False
        self.injected_cookie_names = set()

    def cookies(self, _urls=None):
        return [] if self.unb is None else [{"name": "unb", "value": self.unb}]

    def clear_cookies(self, **_kwargs):
        self.unb = None

    def add_cookies(self, records):
        self.injected_cookie_names = {record["name"] for record in records}
        for record in records:
            if record["name"] == "unb":
                self.unb = record["value"]

    def close(self):
        self.closed = True


class _Browser:
    def __init__(self, persistent_context, isolated_context=None):
        self.contexts = [persistent_context] if persistent_context else []
        self.isolated_context = isolated_context or _Context()
        self.new_context_calls = 0

    def new_context(self, **_kwargs):
        self.new_context_calls += 1
        return self.isolated_context


def _service(unb):
    service = PlaywrightSliderService.__new__(PlaywrightSliderService)
    service.pure_user_id = "cuihua"
    service.context = _Context(unb)
    return service


class ExternalWslChromeIdentityTest(unittest.TestCase):
    def test_external_context_rejects_missing_or_mismatched_account(self):
        cases = [
            (None, "验证上下文缺少目标闲鱼账号"),
            ("another-account", "登录账号不匹配"),
        ]
        for browser_unb, message in cases:
            with self.subTest(browser_unb=browser_unb):
                service = _service(browser_unb)
                with self.assertRaisesRegex(RuntimeError, message):
                    service._validate_external_browser_identity(
                        "cookie2=redacted; unb=target-account"
                    )

    def test_external_context_accepts_matching_platform_identity(self):
        service = _service("target-account")

        service._validate_external_browser_identity(
            "unb=target-account; cookie2=redacted"
        )

    def test_logged_out_profile_uses_temporary_account_context(self):
        persistent_context = _Context()
        isolated_context = _Context()
        service = _service(None)
        service.browser = _Browser(persistent_context, isolated_context)
        service._external_isolated_context = False

        selected = service._prepare_external_browser_context(
            "unb=target-account; cookie2=redacted"
        )

        self.assertIs(selected, isolated_context)
        self.assertEqual(service.browser.new_context_calls, 1)
        self.assertTrue(service._external_isolated_context)
        self.assertEqual(isolated_context.unb, "target-account")
        self.assertEqual(
            isolated_context.injected_cookie_names,
            {"unb", "cookie2"},
        )
        service.browser = None
        service.context = None

    def test_matching_profile_is_reused_without_cookie_injection(self):
        persistent_context = _Context("target-account")
        service = _service(None)
        service.browser = _Browser(persistent_context)
        service._external_isolated_context = True

        selected = service._prepare_external_browser_context(
            "unb=target-account; cookie2=redacted"
        )

        self.assertIs(selected, persistent_context)
        self.assertEqual(service.browser.new_context_calls, 0)
        self.assertFalse(service._external_isolated_context)
        self.assertEqual(persistent_context.injected_cookie_names, set())
        service.browser = None
        service.context = None

    def test_different_persistent_account_is_rejected(self):
        persistent_context = _Context("another-account")
        service = _service(None)
        service.browser = _Browser(persistent_context)
        service._external_isolated_context = False

        with self.assertRaisesRegex(RuntimeError, "登录账号不匹配"):
            service._prepare_external_browser_context(
                "unb=target-account; cookie2=redacted"
            )

        self.assertEqual(service.browser.new_context_calls, 0)
        service.browser = None
        service.context = None


if __name__ == "__main__":
    unittest.main()

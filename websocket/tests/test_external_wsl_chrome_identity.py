import pytest

from common.services.captcha.slider_stealth import PlaywrightSliderService


class _Context:
    def __init__(self, unb=None):
        self.unb = unb

    def cookies(self, _urls):
        return [] if self.unb is None else [{"name": "unb", "value": self.unb}]


def _service(unb):
    service = PlaywrightSliderService.__new__(PlaywrightSliderService)
    service.pure_user_id = "cuihua"
    service.context = _Context(unb)
    return service


@pytest.mark.parametrize(
    ("browser_unb", "message"),
    [
        (None, "未登录目标闲鱼账号"),
        ("another-account", "登录账号不匹配"),
    ],
)
def test_external_wsl_chrome_rejects_missing_or_mismatched_account(browser_unb, message):
    service = _service(browser_unb)

    with pytest.raises(RuntimeError, match=message):
        service._validate_external_browser_identity(
            "cookie2=redacted; unb=target-account"
        )


def test_external_wsl_chrome_accepts_matching_platform_identity():
    service = _service("target-account")

    service._validate_external_browser_identity(
        "unb=target-account; cookie2=redacted"
    )

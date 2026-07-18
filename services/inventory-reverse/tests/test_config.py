from inventory_reverse.config import mask_secret


def test_mask_secret_empty() -> None:
    assert mask_secret("") == ""
    assert mask_secret(None) == ""


def test_mask_secret_short_value() -> None:
    assert mask_secret("abc") == "***"


def test_mask_secret_long_value() -> None:
    assert mask_secret("abcdefghijklmnop") == "abc***nop"

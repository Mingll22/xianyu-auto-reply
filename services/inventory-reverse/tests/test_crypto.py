import re

from inventory_reverse.crypto import encode_login_username, encrypt_login_fields, encrypt_password


def test_password_encrypt_returns_256_hex() -> None:
    encrypted = encrypt_password("secret")
    assert re.fullmatch(r"[0-9a-f]{256}", encrypted)


def test_same_plaintext_encrypts_differently() -> None:
    first = encrypt_password("same")
    second = encrypt_password("same")
    assert first != second


def test_username_encoded_before_encrypt() -> None:
    assert encode_login_username(" 时光里店长 ") == "%E6%97%B6%E5%85%89%E9%87%8C%E5%BA%97%E9%95%BF"
    encrypted_user, encrypted_password = encrypt_login_fields("时光里店长", "abc")
    assert re.fullmatch(r"[0-9a-f]{256}", encrypted_user)
    assert re.fullmatch(r"[0-9a-f]{256}", encrypted_password)

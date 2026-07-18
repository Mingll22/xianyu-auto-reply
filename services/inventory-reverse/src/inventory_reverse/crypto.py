from __future__ import annotations

import os
from urllib.parse import quote


RSA_E = 0x10001
RSA_N_HEX = (
    "9A568982EE4BF010C38B5195A6F2DC7D66D5E6C02098CF25044CDD031AC08C656"
    "9D7063BB8959CB3FCB5AF572DE355AFA684AF7187948744E673275B494F394AF7F"
    "158841CA8B63BF65F185883F8D773A57ED731EDCD1AF2E0E57CD45F5F3CB4EBDD3"
    "8F4A267E5ED02E7B44B93EDFFDADBDC8368019CD496BEC735BAF9E57125"
)
RSA_N = int(RSA_N_HEX, 16)
RSA_K = 128
CHUNK_SIZE = 117


def _nonzero_random_bytes(size: int) -> bytes:
    result = bytearray()
    while len(result) < size:
        byte = os.urandom(1)[0]
        if byte:
            result.append(byte)
    return bytes(result)


def rsa_encrypt_pkcs1_v15_like(message: str) -> str:
    data = message.encode("latin1")
    encrypted_blocks: list[str] = []

    for offset in range(0, len(data), CHUNK_SIZE):
        chunk = data[offset : offset + CHUNK_SIZE]
        ps_len = RSA_K - len(chunk) - 3
        if ps_len < 8:
            raise ValueError("message is too long for one RSA block")

        encoded = b"\x00\x02" + _nonzero_random_bytes(ps_len) + b"\x00" + chunk
        encrypted = pow(int.from_bytes(encoded, "big"), RSA_E, RSA_N)
        encrypted_blocks.append(f"{encrypted:0{RSA_K * 2}x}")

    return " ".join(encrypted_blocks)


def encode_login_username(username: str) -> str:
    return quote(username.strip(), safe="-_.!~*'()")


def encrypt_username(username: str) -> str:
    return rsa_encrypt_pkcs1_v15_like(encode_login_username(username))


def encrypt_password(password: str) -> str:
    return rsa_encrypt_pkcs1_v15_like(password.strip())


def encrypt_login_fields(username: str, password: str) -> tuple[str, str]:
    return encrypt_username(username), encrypt_password(password)

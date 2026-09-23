import secrets
import time

import pytest
from pydantic import SecretStr

from app.core import crypto
from app.core.config import settings
from app.core.ids import uuid7
from app.core.security import (
    generate_opaque_token,
    hash_opaque_token,
    hash_password,
    verify_password,
)


def test_uuid7_layout_and_ordering() -> None:
    first = uuid7()
    time.sleep(0.002)
    second = uuid7()
    assert first.version == 7
    assert first.variant == "specified in RFC 4122"
    assert first < second
    assert abs((first.int >> 80) - time.time_ns() // 1_000_000) < 5_000


def test_opaque_token_is_128_bit_and_hash_is_sha256() -> None:
    token = generate_opaque_token()
    assert len(token) == 22                      # 16 байт в base64url без паддинга
    assert generate_opaque_token() != token
    assert len(hash_opaque_token(token)) == 32
    assert hash_opaque_token(token) == hash_opaque_token(token)


def test_password_hash_is_argon2id() -> None:
    hashed = hash_password("s3cret")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "s3cret")
    assert not verify_password(hashed, "wrong")
    assert not verify_password("garbage", "s3cret")


# ── AES-GCM для значений в Redis ────────────────────────────────


def test_seal_roundtrip_and_aad_binding() -> None:
    sealed = crypto.seal("qr-token-value", aad="job:1:room:A")
    assert sealed.startswith("v1.")
    assert "qr-token-value" not in sealed
    assert crypto.seal("qr-token-value", aad="job:1:room:A") != sealed      # nonce каждый раз новый
    assert crypto.unseal(sealed, aad="job:1:room:A") == "qr-token-value"

    with pytest.raises(crypto.DecryptionFailed):
        crypto.unseal(sealed, aad="job:1:room:B")       # блоб из другого номера/задания


@pytest.mark.parametrize(
    "blob",
    [
        "",
        "v1.",
        "v2.abc.def",
        "not-sealed-at-all",
        "v1.!!!.???",
    ],
)
def test_unseal_rejects_garbage(blob: str) -> None:
    with pytest.raises(crypto.DecryptionFailed):
        crypto.unseal(blob, aad="job")


def test_unseal_rejects_tampered_ciphertext() -> None:
    version, nonce, ciphertext = crypto.seal("value", aad="job").split(".")
    flipped = ("b" if ciphertext[0] != "b" else "c") + ciphertext[1:]
    with pytest.raises(crypto.DecryptionFailed):
        crypto.unseal(f"{version}.{nonce}.{flipped}", aad="job")


@pytest.mark.parametrize(
    "configured",
    [secrets.token_urlsafe(32), secrets.token_bytes(32).hex(), " " + secrets.token_urlsafe(32)],
)
def test_print_token_key_accepts_base64_and_hex(
    monkeypatch: pytest.MonkeyPatch, configured: str
) -> None:
    monkeypatch.setattr(settings, "print_token_key", SecretStr(configured))
    crypto.print_token_key.cache_clear()
    try:
        assert len(crypto.print_token_key()) == crypto.KEY_BYTES
    finally:
        crypto.print_token_key.cache_clear()


@pytest.mark.parametrize("configured", ["too-short", secrets.token_urlsafe(16), "zz" * 32])
def test_print_token_key_rejects_wrong_length(
    monkeypatch: pytest.MonkeyPatch, configured: str
) -> None:
    monkeypatch.setattr(settings, "print_token_key", SecretStr(configured))
    crypto.print_token_key.cache_clear()
    try:
        with pytest.raises(ValueError, match="PRINT_TOKEN_KEY"):
            crypto.print_token_key()
    finally:
        crypto.print_token_key.cache_clear()


def test_print_token_key_falls_back_to_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ключа в env нет — выводим из SECRET_KEY: в Redis его всё равно нет."""
    monkeypatch.setattr(settings, "print_token_key", SecretStr(""))
    crypto.print_token_key.cache_clear()
    try:
        derived = crypto.print_token_key()
        crypto.print_token_key.cache_clear()
        assert crypto.print_token_key() == derived          # детерминирован
        assert len(derived) == crypto.KEY_BYTES
        assert settings.secret_key.get_secret_value().encode() not in derived
    finally:
        crypto.print_token_key.cache_clear()

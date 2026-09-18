import time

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

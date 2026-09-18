"""Юнит-тесты кирпичиков auth: политика паролей, keyed hash, лимитер, cookies, конфиг."""

import asyncio

import pytest
from fastapi import Response
from pydantic import ValidationError

from app.core import password_policy
from app.core.config import Settings, settings
from app.core.errors import RateLimited
from app.core.rate_limit import RateLimit
from app.core.security import generate_session_id, keyed_hash, sha256_hex
<<<<<<< HEAD
from app.modules.auth import throttle
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
from app.modules.auth.cookies import set_session_cookies
from app.modules.auth.sessions import session_key_hash


@pytest.mark.parametrize(
    ("password", "problem"),
    [
        ("123456789", "too_short"),
        ("x" * 129, "too_long"),
        ("qwertyuiop", "too_common"),
        ("QwErTyUiOp", "too_common"),        # регистр не спасает
        ("1q2w3e4r5t", "too_common"),
        ("tashkent2026", "too_common"),       # контекстные добавления
        ("reception@demo.hotelos.uz", "matches_email"),
        ("Reception-desk", None),
        ("correct horse battery staple", None),  # пробелы и без спецсимволов — ок
    ],
)
def test_password_policy(password: str, problem: str | None) -> None:
    problems = password_policy.password_problems(password, email="reception@demo.hotelos.uz")
    if problem is None:
        assert problems == []
    else:
        assert problem in problems


def test_password_policy_rejects_email_local_part_and_current() -> None:
    assert "matches_email" in password_policy.password_problems(
        "receptionist", email="receptionist@demo.hotelos.uz"
    )
    assert "same_as_current" in password_policy.password_problems(
        "long-enough-secret", email="a@b.c", current_password="long-enough-secret"
    )


def test_denylist_is_loaded_and_only_long_entries() -> None:
    entries = password_policy._denylist()
    assert len(entries) > 9000
    assert all(len(e) >= password_policy.MIN_LENGTH for e in entries)


def test_keyed_hash_is_not_plain_sha256_and_separates_purposes() -> None:
    ip = "192.168.1.10"
    assert keyed_hash(ip, purpose="ip") == keyed_hash(ip, purpose="ip")
    assert keyed_hash(ip, purpose="ip") != keyed_hash(ip, purpose="rate_limit_ip")
    assert keyed_hash(ip, purpose="ip") != sha256_hex(ip)


def test_session_id_is_256_bit_and_validated() -> None:
    sid = generate_session_id()
    assert len(sid) == 43
    assert session_key_hash(sid) == sha256_hex(sid)
    for garbage in ("", "short", sid + "x", sid[:-1] + "!", "a" * 4000):
        assert session_key_hash(garbage) is None


def test_cookies_are_secure_outside_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "environment", "production")
    response = Response()
    set_session_cookies(response, sid="s" * 43, csrf_token="t", max_age=100)
    headers = response.headers.getlist("set-cookie")
    assert len(headers) == 2
    for header in headers:
        attrs = {part.strip().lower() for part in header.split(";")[1:]}
        assert {"secure", "samesite=strict", "path=/", "max-age=100"} <= attrs


def test_secret_key_is_validated_outside_local() -> None:
    base = {"db_app_password": "x", "_env_file": None}
    with pytest.raises(ValidationError):
        Settings(environment="production", secret_key="too-short", **base)
    with pytest.raises(ValidationError):
        Settings(environment="production", secret_key="local-dev-" + "x" * 40, **base)
    Settings(environment="production", secret_key="k" * 48, **base)
    Settings(environment="local", secret_key="local-dev-only-not-a-secret", **base)


async def test_rate_limit_sliding_window() -> None:
    async def key_fn(request) -> str:
        return "unit"

    limiter = RateLimit(key_fn, limit=3, window=1, scope="unit_test")
    for _ in range(3):
        await limiter.hit("k")
    with pytest.raises(RateLimited) as exc:
        await limiter.hit("k")
    assert exc.value.headers == {"Retry-After": "1"}
    await limiter.hit("other-key")        # ключи независимы

    await asyncio.sleep(1.05)             # окно сдвинулось
    await limiter.hit("k")


def test_rate_limit_rejects_bad_config() -> None:
    async def key_fn(request) -> str:
        return "x"

    with pytest.raises(ValueError):
        RateLimit(key_fn, limit=0, window=60, scope="bad")
<<<<<<< HEAD


def test_login_delay_schedule() -> None:
    assert [throttle.delay_for(n) for n in range(7)] == [0, 1, 2, 4, 8, 8, 8]
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

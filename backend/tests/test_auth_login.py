"""POST /auth/login: cookies, тенант, защита от перебора и user enumeration."""

import statistics
import time
from uuid import uuid4

from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import settings
from app.core.security import password_hasher, sha256_hex, verify_password
from app.db.redis import redis
from app.modules.auth.sessions import SESSION_KEY
from app.modules.staff.models import StaffRole
from tests.conftest import (
    DEFAULT_PASSWORD,
    MakeStaff,
    Tenants,
    api_client,
    clear_rate_limits,
    db_execute,
    login,
    login_as,
)

INVALID = {
    "error": {
        "code": "invalid_credentials",
        "message": "Invalid hotel, email or password",
        "details": {},
    }
}


async def _error_code(request) -> str:
    return (await request).json()["error"]["code"]


def _cookie_attrs(response, name: str) -> set[str]:
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{name}="):
            return {part.strip().lower() for part in header.split(";")[1:]}
    raise AssertionError(f"cookie {name} not set")


async def test_login_sets_cookies_and_me_returns_own_tenant(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    staff = await make_staff(tenants.a, role=StaffRole.HOTEL_ADMIN)
    response = await login_as(client, staff)

    assert response.json() == {
        "staff_user_id": str(staff.id),
        "hotel_id": str(tenants.a.hotel_id),
        "role": "hotel_admin",
    }
    session_attrs = _cookie_attrs(response, "hs_session")
    assert {"httponly", "samesite=strict", "path=/"} <= session_attrs
    assert f"max-age={settings.session_absolute_ttl_seconds}" in session_attrs
    assert "secure" not in session_attrs            # ENVIRONMENT=local
    csrf_attrs = _cookie_attrs(response, "csrf_token")
    assert "httponly" not in csrf_attrs and "samesite=strict" in csrf_attrs
    assert response.headers["cache-control"] == "no-store"

    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    body = me.json()
    assert body["hotel"]["id"] == str(tenants.a.hotel_id)
    assert body["hotel"]["slug"] == "alpha"
    assert body["staff"]["id"] == str(staff.id)
    assert body["staff"]["role"] == "hotel_admin"
    assert "password" not in me.text


async def test_failures_are_indistinguishable(tenants: Tenants, make_staff: MakeStaff) -> None:
    """Неверный пароль / нет email / неактивный сотрудник / неактивный или несуществующий
    отель: байт-в-байт один ответ и сопоставимое время (argon2 выполняется всегда)."""
    timings: dict[str, list[float]] = {}
    async with api_client() as client:
        for round_no in range(6):
            # Свежие аккаунты на каждый раунд: счётчики неудач не копятся до блокировки.
            active = await make_staff(tenants.a)
            inactive = await make_staff(tenants.a, is_active=False)
            in_closed_hotel = await make_staff(tenants.c_inactive)
            ghost = f"ghost-{uuid4().hex[:8]}@alpha.test"
            cases = {
                "wrong_password": ("alpha", active.email, "definitely-wrong-password"),
                "unknown_email": ("alpha", ghost, DEFAULT_PASSWORD),
                "inactive_user": ("alpha", inactive.email, DEFAULT_PASSWORD),  # пароль верный
                "inactive_hotel": ("charlie", in_closed_hotel.email, DEFAULT_PASSWORD),
                "unknown_hotel": ("no-such-hotel", ghost, DEFAULT_PASSWORD),
            }
            for name, (slug, email, password) in cases.items():
                await clear_rate_limits()
                started = time.perf_counter()
                response = await login(client, slug, email, password)
                elapsed = time.perf_counter() - started

                assert response.status_code == 401, name
                assert response.json() == INVALID, name
                assert "set-cookie" not in response.headers, name
                if round_no:   # нулевой раунд — прогрев
                    timings.setdefault(name, []).append(elapsed)

    medians = {name: statistics.median(values) for name, values in timings.items()}
    assert max(medians.values()) / min(medians.values()) < 1.5, medians


async def test_lockout_after_five_failures_then_unlock(
    client, tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    staff = await make_staff(tenants.a)
    codes = [
        await _error_code(login(client, staff.slug, staff.email, f"wrong-password-{i}"))
        for i in range(5)
    ]
    assert codes == ["invalid_credentials"] * 4 + ["account_locked"]

    await clear_rate_limits()   # 5/мин на пару уже исчерпан
    locked = await login(client, staff.slug, staff.email, staff.password)   # пароль верный
    assert locked.status_code == 401
    assert locked.json()["error"]["code"] == "account_locked"
    assert 1 <= int(locked.headers["Retry-After"]) <= settings.login_lock_seconds

    events = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT action, data->>'reason' FROM audit_log WHERE entity_id = :id",
        {"id": staff.id},
    )
    assert events.count(("staff.locked", None)) == 1
    assert events.count(("staff.login.failed", "bad_password")) == 5
    assert events.count(("staff.login.failed", "locked")) == 1

    # Блокировка истекла.
    await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "UPDATE staff_users SET locked_until = now() - interval '1 second' WHERE id = :id",
        {"id": staff.id},
    )
    await clear_rate_limits()
    await login_as(client, staff)
    [(failed, locked_until, last_login_at)] = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT failed_attempts, locked_until, last_login_at FROM staff_users WHERE id = :id",
        {"id": staff.id},
    )
    assert (failed, locked_until) == (0, None)
    assert last_login_at is not None


async def test_success_resets_failure_counter(
    client, tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    staff = await make_staff(tenants.a)
    for i in range(3):
        await login(client, staff.slug, staff.email, f"wrong-password-{i}")
    await login_as(client, staff)
    [(failed,)] = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT failed_attempts FROM staff_users WHERE id = :id", {"id": staff.id},
    )
    assert failed == 0


async def test_unknown_account_locks_exactly_like_a_real_one(tenants: Tenants) -> None:
    """Иначе account_locked после 5 попыток выдавал бы, что email существует."""
    for slug in ("alpha", "no-such-hotel"):
        async with api_client() as client:
            codes = [
                await _error_code(login(client, slug, "ghost@alpha.test", f"wrong-{i}"))
                for i in range(5)
            ]
        assert codes == ["invalid_credentials"] * 4 + ["account_locked"], slug


async def test_outdated_hash_is_upgraded_on_login(
    client, tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(DEFAULT_PASSWORD)
    staff = await make_staff(tenants.a, password_hash=weak)
    await login_as(client, staff)

    [(new_hash,)] = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT password_hash FROM staff_users WHERE id = :id", {"id": staff.id},
    )
    assert new_hash != weak
    assert new_hash.startswith("$argon2id$") and "m=65536,t=3,p=4" in new_hash
    assert not password_hasher.check_needs_rehash(new_hash)
    assert verify_password(new_hash, DEFAULT_PASSWORD)


async def test_relogin_rotates_session(client, tenants: Tenants, make_staff: MakeStaff) -> None:
    staff = await make_staff(tenants.a)
    await login_as(client, staff)
    old_sid = client.cookies["hs_session"]
    await login_as(client, staff)
    assert client.cookies["hs_session"] != old_sid
    assert not await redis.exists(SESSION_KEY.format(sha256_hex(old_sid)))


async def test_validation_error_does_not_echo_password(client) -> None:
    secret = "p" * 300   # длиннее допустимого → 422
    response = await login(client, "alpha", "someone@alpha.test", secret)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert secret not in response.text


async def test_unknown_route_uses_error_format(client) -> None:
    response = await client.get("/api/v1/definitely-not-here")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"

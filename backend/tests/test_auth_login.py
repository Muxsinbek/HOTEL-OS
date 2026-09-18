"""POST /auth/login: cookies, тенант, защита от перебора и user enumeration."""

<<<<<<< HEAD
import asyncio
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
import statistics
import time
from uuid import uuid4

<<<<<<< HEAD
import pytest
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
from argon2 import PasswordHasher
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import settings
<<<<<<< HEAD
from app.core.security import keyed_hash, password_hasher, sha256_hex, verify_password
from app.db.redis import redis
from app.modules.auth import service as auth_service
from app.modules.auth import throttle
=======
from app.core.security import password_hasher, sha256_hex, verify_password
from app.db.redis import redis
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
from app.modules.auth.sessions import SESSION_KEY
from app.modules.staff.models import StaffRole
from tests.conftest import (
    DEFAULT_PASSWORD,
    MakeStaff,
<<<<<<< HEAD
    StaffAccount,
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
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


<<<<<<< HEAD
async def _fail(ip: str, slug: str, email: str, times: int = 1) -> list[str]:
    """N неудачных входов с одного IP (rate limit между ними снимается)."""
    codes = []
    async with api_client(ip=ip) as client:
        for i in range(times):
            await clear_rate_limits()
            codes.append(await _error_code(login(client, slug, email, f"wrong-password-{i}")))
    return codes


=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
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


<<<<<<< HEAD
# ── User enumeration ────────────────────────────────────────────


async def _failure_cases(tenants: Tenants, make_staff: MakeStaff) -> dict[str, tuple]:
    """Пять видов неудачного входа; свежие аккаунты — чтобы не копились задержки."""
    active = await make_staff(tenants.a)
    inactive = await make_staff(tenants.a, is_active=False)
    in_closed_hotel = await make_staff(tenants.c_inactive)
    ghost = f"ghost-{uuid4().hex[:8]}@alpha.test"
    return {
        "wrong_password": ("alpha", active.email, "definitely-wrong-password"),
        "unknown_email": ("alpha", ghost, DEFAULT_PASSWORD),
        "inactive_user": ("alpha", inactive.email, DEFAULT_PASSWORD),   # пароль верный
        "inactive_hotel": ("charlie", in_closed_hotel.email, DEFAULT_PASSWORD),
        "unknown_hotel": ("no-such-hotel", ghost, DEFAULT_PASSWORD),
    }


async def test_failures_are_indistinguishable_by_response(
    tenants: Tenants, make_staff: MakeStaff
) -> None:
    """Байт-в-байт один ответ. Детерминированно — живёт в блокирующем прогоне."""
    cases = await _failure_cases(tenants, make_staff)
    async with api_client() as client:
        for name, (slug, email, password) in cases.items():
            await clear_rate_limits()
            response = await login(client, slug, email, password)
            assert response.status_code == 401, name
            assert response.json() == INVALID, name
            assert "set-cookie" not in response.headers, name


@pytest.mark.timing
async def test_failures_are_indistinguishable_by_timing(
    tenants: Tenants, make_staff: MakeStaff
) -> None:
    """Сопоставимое время ответа (argon2 выполняется во всех ветках).

    Чувствителен к шуму машины → маркер timing, в CI отдельная неблокирующая джоба.
    """
    timings: dict[str, list[float]] = {}
    async with api_client() as client:
        for round_no in range(6):
            cases = await _failure_cases(tenants, make_staff)
=======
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
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
            for name, (slug, email, password) in cases.items():
                await clear_rate_limits()
                started = time.perf_counter()
                response = await login(client, slug, email, password)
                elapsed = time.perf_counter() - started
<<<<<<< HEAD
                assert response.status_code == 401, name
=======

                assert response.status_code == 401, name
                assert response.json() == INVALID, name
                assert "set-cookie" not in response.headers, name
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
                if round_no:   # нулевой раунд — прогрев
                    timings.setdefault(name, []).append(elapsed)

    medians = {name: statistics.median(values) for name, values in timings.items()}
    assert max(medians.values()) / min(medians.values()) < 1.5, medians


<<<<<<< HEAD
# ── Защита от перебора ──────────────────────────────────────────


async def test_reception_typos_are_delayed_not_locked(
    client, tenants: Tenants, make_staff: MakeStaff, login_delays: list[float]
) -> None:
    """Ночная смена, 7 промахов по раскладке: вход медленнее, но не заблокирован."""
    staff = await make_staff(tenants.a, role=StaffRole.RECEPTION)
    codes = await _fail("10.0.0.1", staff.slug, staff.email, times=7)
    assert codes == ["invalid_credentials"] * 7
    # Перед 2-й…7-й попыткой: 1, 2, 4, 8 и дальше потолок 8 с.
    assert login_delays == [1, 2, 4, 8, 8, 8]

    await clear_rate_limits()
    await login_as(client, staff)                     # верный пароль проходит
    assert login_delays[-1] == 8

    # Успех сбросил задержку: следующая ошибка — снова без ожидания.
    login_delays.clear()
    assert await _fail("10.0.0.1", staff.slug, staff.email) == ["invalid_credentials"]
    assert login_delays == []


async def test_delay_is_per_account_and_ip(
    tenants: Tenants, make_staff: MakeStaff, login_delays: list[float]
) -> None:
    staff = await make_staff(tenants.a)
    colleague = await make_staff(tenants.a)
    await _fail("10.1.0.1", staff.slug, staff.email, times=3)
    assert login_delays == [1, 2]

    login_delays.clear()
    await _fail("10.1.0.2", staff.slug, staff.email)          # другой IP
    await _fail("10.1.0.1", colleague.slug, colleague.email)  # другой аккаунт
    assert login_delays == []

    # Счётчик задержки живёт 15 минут с последней неудачи.
    key = throttle.DELAY_KEY.format(
        account=throttle.account_key(staff.slug, staff.email),
        ip=keyed_hash("10.1.0.1", purpose="ip"),
    )
    assert settings.login_delay_reset_seconds - 5 <= await redis.ttl(key) <= (
        settings.login_delay_reset_seconds
    )


async def test_delay_really_slows_the_response(
    tenants: Tenants, make_staff: MakeStaff, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Без подмены sleep: вторая попытка после ошибки — не быстрее 1 с (нижняя граница
    не зависит от шума машины, поэтому тест в блокирующем прогоне)."""
    monkeypatch.setattr(auth_service, "_sleep", asyncio.sleep)
    staff = await make_staff(tenants.a)
    async with api_client(ip="10.2.0.1") as client:
        await login(client, staff.slug, staff.email, "wrong-password")
        started = time.perf_counter()
        response = await login(client, staff.slug, staff.email, "wrong-password")
    assert response.status_code == 401
    assert time.perf_counter() - started >= 1.0


async def test_hotel_admin_is_locked_after_five_failures_then_unlocks(
    client, tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    admin = await make_staff(tenants.a, role=StaffRole.HOTEL_ADMIN)
    codes = [
        await _error_code(login(client, admin.slug, admin.email, f"wrong-password-{i}"))
=======
async def test_lockout_after_five_failures_then_unlock(
    client, tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    staff = await make_staff(tenants.a)
    codes = [
        await _error_code(login(client, staff.slug, staff.email, f"wrong-password-{i}"))
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
        for i in range(5)
    ]
    assert codes == ["invalid_credentials"] * 4 + ["account_locked"]

    await clear_rate_limits()   # 5/мин на пару уже исчерпан
<<<<<<< HEAD
    locked = await login(client, admin.slug, admin.email, admin.password)   # пароль верный
=======
    locked = await login(client, staff.slug, staff.email, staff.password)   # пароль верный
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    assert locked.status_code == 401
    assert locked.json()["error"]["code"] == "account_locked"
    assert 1 <= int(locked.headers["Retry-After"]) <= settings.login_lock_seconds

    events = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT action, data->>'reason' FROM audit_log WHERE entity_id = :id",
<<<<<<< HEAD
        {"id": admin.id},
    )
    assert events.count(("staff.locked", "admin_failed_attempts")) == 1
=======
        {"id": staff.id},
    )
    assert events.count(("staff.locked", None)) == 1
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    assert events.count(("staff.login.failed", "bad_password")) == 5
    assert events.count(("staff.login.failed", "locked")) == 1

    # Блокировка истекла.
    await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "UPDATE staff_users SET locked_until = now() - interval '1 second' WHERE id = :id",
<<<<<<< HEAD
        {"id": admin.id},
    )
    await clear_rate_limits()
    await login_as(client, admin)
    [(failed, locked_until, last_login_at)] = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT failed_attempts, locked_until, last_login_at FROM staff_users WHERE id = :id",
        {"id": admin.id},
=======
        {"id": staff.id},
    )
    await clear_rate_limits()
    await login_as(client, staff)
    [(failed, locked_until, last_login_at)] = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT failed_attempts, locked_until, last_login_at FROM staff_users WHERE id = :id",
        {"id": staff.id},
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    )
    assert (failed, locked_until) == (0, None)
    assert last_login_at is not None


<<<<<<< HEAD
async def _distributed(slug: str, email: str, ips: list[str], total: int) -> list[str]:
    codes: list[str] = []
    for i in range(total):
        codes += await _fail(ips[i % len(ips)], slug, email)
    return codes


async def test_distributed_attack_locks_the_account(
    tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    staff = await make_staff(tenants.a, role=StaffRole.RECEPTION)
    ips = ["10.30.0.1", "10.30.0.2", "10.30.0.3"]
    codes = await _distributed(staff.slug, staff.email, ips, total=20)
    assert codes == ["invalid_credentials"] * 19 + ["account_locked"]

    async with api_client(ip="10.30.0.200") as client:     # и с «чистого» IP — тоже
        await clear_rate_limits()
        response = await login(client, staff.slug, staff.email, staff.password)
        assert response.json()["error"]["code"] == "account_locked"

    events = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT data->>'reason' FROM audit_log WHERE entity_id = :id AND action = 'staff.locked'",
        {"id": staff.id},
    )
    assert events == [("distributed_attack",)]


async def test_many_failures_from_two_ips_do_not_lock(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    """20+ неудач с двух IP (две смены за одним логином) — не атака, блокировки нет."""
    staff = await make_staff(tenants.a)
    codes = await _distributed(staff.slug, staff.email, ["10.31.0.1", "10.31.0.2"], total=24)
    assert set(codes) == {"invalid_credentials"}
    await clear_rate_limits()
    await login_as(client, staff)


async def test_unknown_account_is_protected_exactly_like_reception(
    tenants: Tenants, make_staff: MakeStaff, login_delays: list[float]
) -> None:
    """Задержки и распределённая блокировка не должны выдавать, существует ли email."""
    real = await make_staff(tenants.a, role=StaffRole.RECEPTION)
    ghost = f"ghost-{uuid4().hex[:8]}@alpha.test"
    ips = ["10.32.0.1", "10.32.0.2", "10.32.0.3"]

    observed = {}
    for email in (real.email, ghost):
        login_delays.clear()
        codes = await _distributed("alpha", email, ips, total=21)
        observed[email] = (codes, list(login_delays))
    assert observed[real.email] == observed[ghost]
    assert observed[ghost][0][-2:] == ["account_locked", "account_locked"]


=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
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


<<<<<<< HEAD
# ── Прочее ──────────────────────────────────────────────────────
=======
async def test_unknown_account_locks_exactly_like_a_real_one(tenants: Tenants) -> None:
    """Иначе account_locked после 5 попыток выдавал бы, что email существует."""
    for slug in ("alpha", "no-such-hotel"):
        async with api_client() as client:
            codes = [
                await _error_code(login(client, slug, "ghost@alpha.test", f"wrong-{i}"))
                for i in range(5)
            ]
        assert codes == ["invalid_credentials"] * 4 + ["account_locked"], slug
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f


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
<<<<<<< HEAD
    staff: StaffAccount = await make_staff(tenants.a)
=======
    staff = await make_staff(tenants.a)
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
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

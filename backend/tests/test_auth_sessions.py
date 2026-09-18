"""Сессии персонала: logout, logout-all, деактивация, смена пароля, TTL, гигиена хранения."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from app.core.config import settings
from app.core.security import sha256_hex
from app.db.redis import redis
from app.modules.auth.sessions import SESSION_KEY, USER_INDEX_KEY
from tests.conftest import (
    MakeStaff,
    Tenants,
    api_client,
    csrf,
    db_execute,
    login,
    login_as,
)

ME = "/api/v1/auth/me"


def _session_key(sid: str) -> str:
    return SESSION_KEY.format(sha256_hex(sid))


async def _me_with_sid(sid: str) -> int:
    """Запрос «вручную сохранённой» cookie — как если бы клиент её не удалил."""
    async with api_client() as replay:
        response = await replay.get(ME, headers={"Cookie": f"hs_session={sid}"})
    return response.status_code


async def test_logout_invalidates_session_immediately(
    tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    staff = await make_staff(tenants.a)
    async with api_client() as client:
        await login_as(client, staff)
        sid = client.cookies["hs_session"]
        response = await client.post("/api/v1/auth/logout", headers=csrf(client))
        assert response.status_code == 204
        assert "hs_session" not in client.cookies    # cookie удалена ответом

    assert await _me_with_sid(sid) == 401
    assert not await redis.exists(_session_key(sid))
    assert not await redis.sismember(USER_INDEX_KEY.format(staff.id), sha256_hex(sid))
    actions = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT action FROM audit_log WHERE actor_staff_id = :id", {"id": staff.id},
    )
    assert ("staff.logout",) in actions


async def test_logout_all_kills_every_session(tenants: Tenants, make_staff: MakeStaff) -> None:
    staff = await make_staff(tenants.a)
    async with api_client() as c1, api_client() as c2, api_client() as c3:
        for c in (c1, c2, c3):
            await login_as(c, staff)
        sids = [c.cookies["hs_session"] for c in (c1, c2, c3)]

        response = await c1.post("/api/v1/auth/logout-all", headers=csrf(c1))
        assert response.status_code == 200
        assert response.json() == {"revoked_sessions": 3}

    for sid in sids:
        assert await _me_with_sid(sid) == 401
    assert await redis.scard(USER_INDEX_KEY.format(staff.id)) == 0


async def test_deactivated_staff_gets_401_and_sessions_are_deleted(
    tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    staff = await make_staff(tenants.a)
    async with api_client() as c1, api_client() as c2:
        await login_as(c1, staff)
        await login_as(c2, staff)
        assert (await c1.get(ME)).status_code == 200

        # Деактивация мимо API — прямым SQL.
        await db_execute(
            migrator_engine, tenants.a.hotel_id,
            "UPDATE staff_users SET is_active = false WHERE id = :id", {"id": staff.id},
        )
        response = await c1.get(ME)
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "not_authenticated"

    assert await redis.scard(USER_INDEX_KEY.format(staff.id)) == 0   # и сессия c2 тоже


async def test_password_change_keeps_current_session_and_kills_others(
    tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    staff = await make_staff(tenants.a)
    new_password = "a-brand-new-passphrase"
    async with api_client() as current, api_client() as other:
        await login_as(current, staff)
        await login_as(other, staff)
        response = await current.post(
            "/api/v1/auth/password/change",
            json={"current_password": staff.password, "new_password": new_password},
            headers=csrf(current),
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"revoked_sessions": 1}
        assert (await current.get(ME)).status_code == 200
        assert (await other.get(ME)).status_code == 401

    async with api_client() as fresh:
        assert (await login(fresh, staff.slug, staff.email, staff.password)).status_code == 401
        assert (await login(fresh, staff.slug, staff.email, new_password)).status_code == 200
    actions = await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "SELECT action FROM audit_log WHERE actor_staff_id = :id", {"id": staff.id},
    )
    assert ("staff.password_changed",) in actions


@pytest.mark.parametrize(
    ("new_password", "reason"),
    [
        ("short-pw", "too_short"),
        ("QwertyUiop", "too_common"),
        ("{email}", "matches_email"),
        ("{current}", "same_as_current"),
    ],
)
async def test_password_change_enforces_policy(
    client, tenants: Tenants, make_staff: MakeStaff, new_password: str, reason: str
) -> None:
    staff = await make_staff(tenants.a)
    await login_as(client, staff)
    new_password = new_password.format(email=staff.email, current=staff.password)
    response = await client.post(
        "/api/v1/auth/password/change",
        json={"current_password": staff.password, "new_password": new_password},
        headers=csrf(client),
    )
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "weak_password"
    assert reason in body["details"]["reasons"]


async def test_password_change_with_wrong_current_password(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    staff = await make_staff(tenants.a)
    await login_as(client, staff)
    response = await client.post(
        "/api/v1/auth/password/change",
        json={"current_password": "not-my-password", "new_password": "a-brand-new-passphrase"},
        headers=csrf(client),
    )
    # 400, не 401: сессия жива, фронт не должен считать пользователя разлогиненным.
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_credentials"
    assert (await client.get(ME)).status_code == 200


async def test_idle_ttl_is_extended_at_most_once_a_minute(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    staff = await make_staff(tenants.a)
    await login_as(client, staff)
    key = _session_key(client.cookies["hs_session"])
    idle = settings.session_idle_ttl_seconds
    assert idle - 5 <= await redis.ttl(key) <= idle

    await redis.expire(key, idle - 30)          # продлевали 30 с назад → рано
    await client.get(ME)
    assert await redis.ttl(key) <= idle - 30

    await redis.expire(key, idle - 120)         # 2 минуты назад → продлеваем
    await client.get(ME)
    assert await redis.ttl(key) >= idle - 5


async def test_absolute_expiry_caps_and_ends_session(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    staff = await make_staff(tenants.a)
    await login_as(client, staff)
    key = _session_key(client.cookies["hs_session"])

    async def set_absolute(delta: timedelta) -> None:
        data = json.loads(await redis.get(key))
        data["absolute_expires_at"] = (datetime.now(UTC) + delta).isoformat()
        await redis.set(key, json.dumps(data), keepttl=True)

    # До absolute осталось 100 с → idle TTL не продлевается дальше него.
    await set_absolute(timedelta(seconds=100))
    await redis.expire(key, 10)
    assert (await client.get(ME)).status_code == 200
    assert 10 < await redis.ttl(key) <= 100

    await set_absolute(timedelta(seconds=-1))
    assert (await client.get(ME)).status_code == 401
    assert not await redis.exists(key)


async def test_expired_sessions_are_pruned_from_user_index(
    tenants: Tenants, make_staff: MakeStaff
) -> None:
    staff = await make_staff(tenants.a)
    async with api_client() as first, api_client() as second:
        await login_as(first, staff)
        stale = first.cookies["hs_session"]
        await redis.delete(_session_key(stale))   # «истекла по TTL»
        await login_as(second, staff)
        live = second.cookies["hs_session"]
    assert await redis.smembers(USER_INDEX_KEY.format(staff.id)) == {sha256_hex(live)}


async def _redis_dump() -> str:
    parts: list[str] = []
    async for key in redis.scan_iter(match="*"):
        parts.append(key)
        kind = await redis.type(key)
        if kind == "string":
            parts.append(str(await redis.get(key)))
        elif kind == "set":
            parts.extend(await redis.smembers(key))
        elif kind == "zset":
            parts.extend(await redis.zrange(key, 0, -1))
        elif kind == "hash":
            parts.append(str(await redis.hgetall(key)))
    return "\n".join(parts)


async def test_raw_sid_never_stored_or_logged(
    tenants: Tenants, make_staff: MakeStaff, caplog: pytest.LogCaptureFixture
) -> None:
    staff = await make_staff(tenants.a)
    with capture_logs() as logs:
        async with api_client() as client:
            await login(client, staff.slug, staff.email, "wrong-password-1")
            await login_as(client, staff)
            sid = client.cookies["hs_session"]
            await client.get(ME)
            await client.get("/api/v1/staff/rooms")
            record = json.loads(await redis.get(_session_key(sid)))
            dump = await _redis_dump()
            await client.post("/api/v1/auth/logout", headers=csrf(client))

    assert set(record) == {
        "staff_user_id", "hotel_id", "role", "created_at", "absolute_expires_at",
        "ip_hash", "ua_hash",
    }
    assert sha256_hex(sid) in dump                 # ключ сессии действительно есть...
    assert sid not in dump                         # ...а сырого sid нет нигде
    logged = repr(logs) + caplog.text
    assert logs, "логи должны были перехватиться"
    assert sid not in logged
    assert staff.email not in logged               # PII: только маска

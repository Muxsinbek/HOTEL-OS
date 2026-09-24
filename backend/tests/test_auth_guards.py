"""CSRF, rate limiting, роли и межтенантная изоляция на уровне HTTP."""
import re

import pytest
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import app
from app.modules.auth.dependencies import (
    csrf_protect,
    get_current_staff,
    require_password_changed,
    require_roles,
    staff_rate_limit,
)
from app.modules.staff.models import StaffRole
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


def _api_routes() -> list[APIRoute]:
    return [r for r in app.routes if isinstance(r, APIRoute)]


def _guarded_routes() -> list[APIRoute]:
    """Все ручки, требующие сессии персонала (/staff, /admin и /auth кроме login)."""
    return [
        r for r in _api_routes()
        if r.path.startswith(("/api/v1/staff", "/api/v1/admin", "/api/v1/auth"))
        and r.path != "/api/v1/auth/login"
    ]


# ── Проводка зависимостей ───────────────────────────────────────


def test_every_guarded_route_runs_the_guard_chain_first() -> None:
    """Любая будущая ручка под /staff или /admin автоматически получает guard, строго в
    порядке аутентификация → смена временного пароля → CSRF → rate limit. Без гейта смены
    пароля — только четыре ручки /auth/*, нужные, чтобы сменить пароль или выйти."""
    routes = _guarded_routes()
    assert {"/api/v1/staff/rooms", "/api/v1/admin/staff", ME} <= {r.path for r in routes}
    session_only = set()
    for route in routes:
        calls = [d.call for d in route.dependant.dependencies]
        if route.path.startswith("/api/v1/auth"):
            assert calls[:3] == [get_current_staff, csrf_protect, staff_rate_limit], route.path
            assert require_password_changed not in calls, route.path
            session_only.add(route.path)
        else:
            assert calls[:4] == [
                get_current_staff, require_password_changed, csrf_protect, staff_rate_limit
            ], route.path
    assert session_only == {
        "/api/v1/auth/me", "/api/v1/auth/password/change",
        "/api/v1/auth/logout", "/api/v1/auth/logout-all",
    }


async def test_guarded_routes_require_session(client) -> None:
    for route in _guarded_routes():
        path = route.path.replace("{staff_id}", "00000000-0000-0000-0000-000000000000")
        for method in route.methods:
            response = await client.request(method, path)
            assert response.status_code == 401, (method, path)
            assert response.json()["error"]["code"] == "not_authenticated"


# ── CSRF ────────────────────────────────────────────────────────


async def test_mutations_without_csrf_header_are_rejected(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    admin = await make_staff(tenants.a, role=StaffRole.HOTEL_ADMIN)
    other = await make_staff(tenants.a)
    await login_as(client, admin)
    mutations = [
        ("/api/v1/auth/logout", None),
        ("/api/v1/auth/logout-all", None),
        ("/api/v1/auth/password/change",
         {"current_password": admin.password, "new_password": "another-long-passphrase"}),
        (f"/api/v1/admin/staff/{other.id}/deactivate", None),
    ]
    for path, body in mutations:
        response = await client.post(path, json=body)
        assert response.status_code == 403, path
        assert response.json()["error"]["code"] == "csrf_failed", path
    # Ни одна мутация не прошла, GET без токена работает.
    assert (await client.get(ME)).status_code == 200
    assert (await client.get("/api/v1/admin/staff")).status_code == 200


async def test_foreign_csrf_token_is_rejected(tenants: Tenants, make_staff: MakeStaff) -> None:
    victim = await make_staff(tenants.a)
    attacker = await make_staff(tenants.a)
    async with api_client() as vc, api_client() as ac:
        await login_as(vc, victim)
        await login_as(ac, attacker)
        victim_sid = vc.cookies["hs_session"]
        foreign = ac.cookies["csrf_token"]

        # 1) Заголовок с чужим токеном, cookie — своя.
        response = await vc.post("/api/v1/auth/logout-all", headers={"X-CSRF-Token": foreign})
        assert response.status_code == 403

    # 2) Подброшенная cookie + такой же заголовок (cookie tossing с поддомена):
    #    наивный double submit это пропустил бы, signed — нет.
    async with api_client() as raw:
        response = await raw.post(
            "/api/v1/auth/logout-all",
            headers={
                "X-CSRF-Token": foreign,
                "Cookie": f"hs_session={victim_sid}; csrf_token={foreign}",
            },
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "csrf_failed"
        me = await raw.get(ME, headers={"Cookie": f"hs_session={victim_sid}"})
        assert me.status_code == 200    # сессия жертвы цела


async def test_me_restores_csrf_cookie(client, tenants: Tenants, make_staff: MakeStaff) -> None:
    staff = await make_staff(tenants.a)
    await login_as(client, staff)
    token = client.cookies["csrf_token"]
    client.cookies.delete("csrf_token")
    await client.get(ME)
    assert client.cookies["csrf_token"] == token
    assert (await client.post("/api/v1/auth/logout", headers=csrf(client))).status_code == 204


# ── Rate limiting ───────────────────────────────────────────────


async def test_login_is_limited_per_ip(tenants: Tenants) -> None:
    async with api_client(ip="10.9.9.9") as client:
        for i in range(10):
            response = await login(client, "alpha", f"user{i}@alpha.test", "wrong-password")
            assert response.status_code == 401
        response = await login(client, "alpha", "user10@alpha.test", "wrong-password")
        assert response.status_code == 429
        assert response.json()["error"]["code"] == "rate_limited"
        assert 1 <= int(response.headers["Retry-After"]) <= 60
    async with api_client(ip="10.9.9.10") as other_ip:
        assert (await login(other_ip, "alpha", "user0@alpha.test", "x")).status_code == 401


async def test_login_is_limited_per_hotel_and_email(tenants: Tenants) -> None:
    for i in range(5):   # разные IP: срабатывает именно лимит пары
        async with api_client(ip=f"10.8.0.{i}") as client:
            assert (await login(client, "alpha", "Target@Alpha.test", "x")).status_code == 401
    async with api_client(ip="10.8.0.99") as client:
        # Регистр и пробелы не помогают обойти лимит: ключ по нормализованной паре.
        response = await login(client, " alpha ", "target@alpha.test", "x")
        assert response.status_code == 429
        assert (await login(client, "alpha", "someone-else@alpha.test", "x")).status_code == 401


async def test_authenticated_requests_are_limited_per_session(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    staff = await make_staff(tenants.a)
    await login_as(client, staff)
    for _ in range(120):
        assert (await client.get(ME)).status_code == 200
    response = await client.get(ME)
    assert response.status_code == 429
    assert "Retry-After" in response.headers
    async with api_client() as other_session:   # у другой сессии свой лимит
        await login_as(other_session, staff)
        assert (await other_session.get(ME)).status_code == 200


# ── Роли ────────────────────────────────────────────────────────


async def test_reception_is_forbidden_on_admin_routes(
    client, tenants: Tenants, make_staff: MakeStaff
) -> None:
    reception = await make_staff(tenants.a, role=StaffRole.RECEPTION)
    other = await make_staff(tenants.a)
    await login_as(client, reception)

    assert (await client.get("/api/v1/staff/rooms")).status_code == 200
    response = await client.get("/api/v1/admin/staff")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    # CSRF в порядке — останавливает именно роль.
    response = await client.post(
        f"/api/v1/admin/staff/{other.id}/deactivate", headers=csrf(client)
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_role_is_read_from_db_not_from_session(
    client, tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    admin = await make_staff(tenants.a, role=StaffRole.HOTEL_ADMIN)
    await login_as(client, admin)
    assert (await client.get("/api/v1/admin/staff")).status_code == 200
    await db_execute(
        migrator_engine, tenants.a.hotel_id,
        "UPDATE staff_users SET role = 'reception' WHERE id = :id", {"id": admin.id},
    )
    assert (await client.get("/api/v1/admin/staff")).status_code == 403


def test_require_roles_rejects_unknown_role() -> None:
    with pytest.raises(ValueError):
        require_roles("super_admin")
    with pytest.raises(ValueError):
        require_roles()


async def test_admin_deactivates_staff_and_their_sessions_die(
    tenants: Tenants, make_staff: MakeStaff
) -> None:
    admin = await make_staff(tenants.a, role=StaffRole.HOTEL_ADMIN)
    victim = await make_staff(tenants.a)
    async with api_client() as ac, api_client() as vc:
        await login_as(ac, admin)
        await login_as(vc, victim)
        response = await ac.post(
            f"/api/v1/admin/staff/{victim.id}/deactivate", headers=csrf(ac)
        )
        assert response.status_code == 200
        assert response.json()["is_active"] is False
        assert (await vc.get(ME)).status_code == 401

        response = await ac.post(f"/api/v1/admin/staff/{admin.id}/deactivate", headers=csrf(ac))
        assert response.status_code == 409


# ── Межтенантная изоляция через API ─────────────────────────────


async def test_staff_of_hotel_a_never_sees_hotel_b(
    tenants: Tenants, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    admin_a = await make_staff(tenants.a, role=StaffRole.HOTEL_ADMIN)
    staff_b = await make_staff(tenants.b)
    b_markers = {
        str(tenants.b.hotel_id), str(staff_b.id), str(tenants.b.staff_id),
        *map(str, tenants.b.room_ids), staff_b.email, "bravo",
    }
    # SSE-ручки этим обходом не проверить: поток не кончается, httpx ждёт его до конца.
    # Их изоляция проверяется отдельно — tests/test_staff_events.py.
    streaming = {r.path for r in _guarded_routes() if (r.openapi_extra or {}).get("x-streaming")}
    assert streaming == {"/api/v1/staff/events"}, streaming
    get_routes = [
        r.path
        for r in _guarded_routes()
        if "GET" in r.methods and "{" not in r.path and r.path not in streaming
    ]

    async with api_client() as client:
        await login_as(client, admin_a)
        for path in get_routes:
            # Попытка подсунуть чужой отель параметром/заголовком ни на что не влияет.
            response = await client.get(
                path,
                params={"hotel_id": str(tenants.b.hotel_id)},
                headers={"X-Hotel-Id": str(tenants.b.hotel_id)},
            )
            assert response.status_code == 200, path
            leaked = [m for m in b_markers if m in response.text]
            assert not leaked, (path, leaked)

        me = (await client.get(ME)).json()
        assert me["hotel"]["id"] == str(tenants.a.hotel_id)
        rooms = (await client.get("/api/v1/staff/rooms")).json()
        assert {r["id"] for r in rooms} >= set(map(str, tenants.a.room_ids))

        # Мутация по id сотрудника чужого отеля: для RLS его не существует.
        response = await client.post(
            f"/api/v1/admin/staff/{staff_b.id}/deactivate", headers=csrf(client)
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"

    [(still_active,)] = await db_execute(
        migrator_engine, tenants.b.hotel_id,
        "SELECT is_active FROM staff_users WHERE id = :id", {"id": staff_b.id},
    )
    assert still_active is True

    async with api_client() as client:   # свои креды со slug чужого отеля
        response = await login(client, "bravo", admin_a.email, admin_a.password)
        assert response.status_code == 401


async def test_reception_is_forbidden_on_every_admin_route(
    tenants: Tenants, make_staff: MakeStaff
) -> None:
    """Любая ручка под /admin — и уже написанная, и будущая — закрыта для reception."""
    reception = await make_staff(tenants.a, role=StaffRole.RECEPTION)
    admin_routes = [r for r in _api_routes() if r.path.startswith("/api/v1/admin")]
    assert len(admin_routes) >= 10
    async with api_client() as client:
        await login_as(client, reception)
        for route in admin_routes:
            path = route.path.replace("{code}", "taxi")
            path = re.sub(r"\{[a-z_]+\}", "00000000-0000-0000-0000-000000000000", path)
            for method in route.methods:
                body = None if method == "GET" else {}
                response = await client.request(method, path, json=body, headers=csrf(client))
                assert response.status_code == 403, (method, path, response.text)
                assert response.json()["error"]["code"] == "forbidden"

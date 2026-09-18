"""Принудительная смена пароля, выданного администратором (must_change_password)."""

import re

from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncEngine

from app.main import app
from app.modules.staff.models import StaffRole
from tests.conftest import (
    MakeHotel,
    MakeStaff,
    StaffAccount,
    api_client,
    csrf,
    db_execute,
    logged_in,
    login,
)

STAFF = "/api/v1/admin/staff"
ME = "/api/v1/auth/me"
ROOMS = "/api/v1/staff/rooms"
NEW_PASSWORD = "my-own-long-passphrase"


async def _create(client, hotel_slug: str, role: str = "reception", **extra) -> tuple[str, str]:
    email = f"new-{role}@{hotel_slug}.test"
    response = await client.post(
        STAFF,
        json={"email": email, "full_name": "New", "role": role, **extra},
        headers=csrf(client),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["staff"]["must_change_password"] is True
    return email, body["temporary_password"] or extra["password"]


async def test_new_staff_must_change_password_before_working(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        email, temporary = await _create(client, hotel.slug)

    async with api_client(ip="10.70.0.1") as newbie:
        response = await login(newbie, hotel.slug, email, temporary)
        assert response.status_code == 200
        assert response.json()["must_change_password"] is True

        me = await newbie.get(ME)
        assert me.status_code == 200
        assert me.json()["staff"]["must_change_password"] is True
        blocked = await newbie.get(ROOMS)
        assert blocked.status_code == 403
        assert blocked.json()["error"]["code"] == "password_change_required"

        same = await newbie.post(
            "/api/v1/auth/password/change",
            json={"current_password": temporary, "new_password": temporary},
            headers=csrf(newbie),
        )
        assert same.status_code == 422                    # оставить временный нельзя
        changed = await newbie.post(
            "/api/v1/auth/password/change",
            json={"current_password": temporary, "new_password": NEW_PASSWORD},
            headers=csrf(newbie),
        )
        assert changed.status_code == 200
        assert (await newbie.get(ME)).json()["staff"]["must_change_password"] is False
        assert (await newbie.get(ROOMS)).status_code == 200   # та же сессия, без перелогина

    [(flag,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT must_change_password FROM staff_users WHERE email = :e", {"e": email},
    )
    assert flag is False


async def test_admin_chosen_password_also_requires_change(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        email, password = await _create(client, hotel.slug, password="chosen-by-the-admin")
    async with api_client(ip="10.70.0.2") as newbie:
        response = await login(newbie, hotel.slug, email, password)
        assert response.json()["must_change_password"] is True
        assert (await newbie.get(ROOMS)).status_code == 403


async def test_reset_by_admin_sets_the_flag_again(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    staff = await make_staff(hotel)                      # обычный сотрудник, флаг снят
    async with logged_in(admin) as client:
        reset = await client.post(
            f"{STAFF}/{staff.id}/reset-password", json={}, headers=csrf(client)
        )
        temporary = reset.json()["temporary_password"]
        listed = {s["id"]: s for s in (await client.get(STAFF)).json()}
        assert listed[str(staff.id)]["must_change_password"] is True
        # Снять флаг за сотрудника администратор не может.
        patched = await client.patch(
            f"{STAFF}/{staff.id}", json={"must_change_password": False}, headers=csrf(client)
        )
        assert patched.status_code == 422
    async with api_client(ip="10.70.0.3") as victim:
        await login(victim, staff.slug, staff.email, temporary)
        response = await victim.get(ROOMS)
        assert response.json()["error"]["code"] == "password_change_required"


async def test_pending_admin_is_blocked_everywhere_except_auth(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    """Даже hotel_admin с временным паролем не работает ни с одной ручкой /staff, /admin."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        email, temporary = await _create(client, hotel.slug, role="hotel_admin")
    pending = StaffAccount(admin.id, hotel, email, temporary, StaffRole.HOTEL_ADMIN)

    routes = [
        r for r in app.routes
        if isinstance(r, APIRoute) and r.path.startswith(("/api/v1/staff", "/api/v1/admin"))
    ]
    assert len(routes) >= 12
    async with logged_in(pending, ip="10.70.0.4") as client:
        for route in routes:
            path = route.path.replace("{code}", "taxi")
            path = re.sub(r"\{[a-z_]+\}", "00000000-0000-0000-0000-000000000000", path)
            for method in route.methods:
                body = None if method == "GET" else {}
                response = await client.request(method, path, json=body, headers=csrf(client))
                assert response.status_code == 403, (method, path)
                assert response.json()["error"]["code"] == "password_change_required"
        assert (await client.get(ME)).status_code == 200
        # Выйти можно всегда: иначе на общем компьютере ресепшена осталась бы живая сессия.
        logout = await client.post("/api/v1/auth/logout", headers=csrf(client))
        assert logout.status_code == 204

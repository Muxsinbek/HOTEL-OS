"""Phase 4: управление персоналом (/api/v1/admin/staff)."""

from sqlalchemy.ext.asyncio import AsyncEngine

from app.modules.staff.models import StaffRole
from tests.conftest import (
    MakeHotel,
    MakeStaff,
    StaffAccount,
    Tenants,
    api_client,
    clear_rate_limits,
    csrf,
    db_execute,
    logged_in,
    login,
)

STAFF = "/api/v1/admin/staff"


async def _error_code(response) -> str:
    return response.json()["error"]["code"]


async def test_create_staff_with_generated_password(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        response = await client.post(
            STAFF,
            json={"email": " Night.Shift@Example.UZ ", "full_name": " Night   Shift ",
                  "role": "reception"},
            headers=csrf(client),
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["staff"]["email"] == "night.shift@example.uz"
        assert body["staff"]["full_name"] == "Night Shift"
        temporary = body["temporary_password"]
        assert temporary and len(temporary) == 16

        duplicate = await client.post(
            STAFF,
            json={"email": "night.shift@example.uz", "full_name": "X", "role": "reception"},
            headers=csrf(client),
        )
        assert duplicate.status_code == 409

        weak = await client.post(
            STAFF,
            json={"email": "weak@example.uz", "full_name": "W", "role": "reception",
                  "password": "qwertyuiop"},
            headers=csrf(client),
        )
        assert weak.status_code == 422 and await _error_code(weak) == "weak_password"

    async with api_client(ip="10.40.0.1") as fresh:
        response = await login(fresh, hotel.slug, "night.shift@example.uz", temporary)
        assert response.status_code == 200
        assert response.json()["role"] == "reception"


async def test_role_change_takes_effect_immediately(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    receptionist = await make_staff(hotel, role=StaffRole.RECEPTION)
    async with logged_in(admin) as ac, logged_in(receptionist, ip="10.40.0.2") as rc:
        assert (await rc.get(STAFF)).status_code == 403
        promoted = await ac.patch(
            f"{STAFF}/{receptionist.id}", json={"role": "hotel_admin"}, headers=csrf(ac)
        )
        assert promoted.json()["role"] == "hotel_admin"
        assert (await rc.get(STAFF)).status_code == 200   # та же сессия, новая роль


async def test_last_active_admin_cannot_be_removed(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    other_admin = StaffAccount(hotel.staff_id, hotel, "", "", StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        # Пока есть второй админ — его можно понизить.
        response = await client.patch(
            f"{STAFF}/{other_admin.id}", json={"role": "reception"}, headers=csrf(client)
        )
        assert response.status_code == 200
        # Теперь admin — последний: понизить себя нельзя.
        response = await client.patch(
            f"{STAFF}/{admin.id}", json={"role": "reception"}, headers=csrf(client)
        )
        assert response.status_code == 409
        assert (await client.get(STAFF)).status_code == 200


async def test_deactivate_and_activate(make_hotel: MakeHotel, make_staff: MakeStaff) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    staff = await make_staff(hotel)
    async with logged_in(admin) as client:
        response = await client.post(f"{STAFF}/{staff.id}/deactivate", headers=csrf(client))
        assert response.json()["is_active"] is False
        async with api_client(ip="10.40.0.3") as other:
            assert (await login(other, staff.slug, staff.email, staff.password)).status_code == 401
        response = await client.post(f"{STAFF}/{staff.id}/activate", headers=csrf(client))
        assert response.json()["is_active"] is True
    async with api_client(ip="10.40.0.4") as other:
        assert (await login(other, staff.slug, staff.email, staff.password)).status_code == 200


async def test_unlock_admin_after_failed_attempts(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    locked_admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with api_client(ip="10.41.0.1") as attacker:
        codes = [
            await _error_code(await login(attacker, hotel.slug, locked_admin.email, f"wrong-{i}"))
            for i in range(5)
        ]
    assert codes == ["invalid_credentials"] * 5          # блокировка снаружи не видна

    async with logged_in(admin) as client:
        listed = {s["id"]: s for s in (await client.get(STAFF)).json()}
        assert listed[str(locked_admin.id)]["locked_until"] is not None
        response = await client.post(f"{STAFF}/{locked_admin.id}/unlock", headers=csrf(client))
        assert response.status_code == 200
        assert response.json()["locked_until"] is None
        assert response.json()["failed_attempts"] == 0

    await clear_rate_limits()
    async with api_client(ip="10.41.0.1") as same_ip:
        response = await login(same_ip, hotel.slug, locked_admin.email, locked_admin.password)
        assert response.status_code == 200
    events = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT data->>'was_locked' FROM audit_log WHERE action = 'staff.unlocked' "
        "AND entity_id = :id",
        {"id": locked_admin.id},
    )
    assert events == [("true",)]


async def test_unlock_clears_distributed_attack_window(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    """После разблокировки одна опечатка не должна сразу заблокировать снова."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    staff = await make_staff(hotel)
    ips = ["10.42.0.1", "10.42.0.2", "10.42.0.3"]
    for i in range(20):
        await clear_rate_limits()
        async with api_client(ip=ips[i % 3]) as attacker:
            code = await _error_code(await login(attacker, hotel.slug, staff.email, "wrong-pass"))
    assert code == "account_locked"

    async with logged_in(admin) as client:
        await client.post(f"{STAFF}/{staff.id}/unlock", headers=csrf(client))

    await clear_rate_limits()
    async with api_client(ip="10.42.0.9") as own:
        typo = await login(own, hotel.slug, staff.email, "one-typo-at-night")
        assert await _error_code(typo) == "invalid_credentials"
        assert (await login(own, hotel.slug, staff.email, staff.password)).status_code == 200


async def test_reset_password_kills_sessions(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    staff = await make_staff(hotel)
    async with logged_in(staff, ip="10.43.0.1") as victim, logged_in(admin) as client:
        response = await client.post(
            f"{STAFF}/{staff.id}/reset-password", json={}, headers=csrf(client)
        )
        assert response.status_code == 200
        body = response.json()
        assert body["revoked_sessions"] == 1 and len(body["temporary_password"]) == 16
        assert (await victim.get("/api/v1/auth/me")).status_code == 401

        own = await client.post(f"{STAFF}/{admin.id}/reset-password", json={}, headers=csrf(client))
        assert own.status_code == 409

    async with api_client(ip="10.43.0.2") as fresh:
        assert (await login(fresh, hotel.slug, staff.email, staff.password)).status_code == 401
        new = await login(fresh, hotel.slug, staff.email, body["temporary_password"])
        assert new.status_code == 200


async def test_admin_cannot_touch_staff_of_another_hotel(
    tenants: Tenants, make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    foreign = tenants.b.staff_id
    async with logged_in(admin) as client:
        calls = [
            client.patch(f"{STAFF}/{foreign}", json={"role": "reception"}, headers=csrf(client)),
            client.post(f"{STAFF}/{foreign}/deactivate", headers=csrf(client)),
            client.post(f"{STAFF}/{foreign}/unlock", headers=csrf(client)),
            client.post(f"{STAFF}/{foreign}/reset-password", json={}, headers=csrf(client)),
        ]
        for call in calls:
            response = await call
            assert response.status_code == 404, response.text
    [(role, active)] = await db_execute(
        migrator_engine, tenants.b.hotel_id,
        "SELECT role::text, is_active FROM staff_users WHERE id = :id", {"id": foreign},
    )
    assert (role, active) == ("hotel_admin", True)

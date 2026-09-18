"""Phase 4: включение услуг отеля (/api/v1/admin/services)."""

from app.modules.staff.models import StaffRole
from tests.conftest import MakeHotel, MakeStaff, csrf, logged_in

SERVICES = "/api/v1/admin/services"


def _enabled(items: list[dict]) -> set[str]:
    return {item["code"] for item in items if item["is_enabled"]}


async def test_enable_disable_and_reorder(make_hotel: MakeHotel, make_staff: MakeStaff) -> None:
    hotel = await make_hotel()       # в фикстуре у отеля включено только такси
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        listed = (await client.get(SERVICES)).json()
        assert {item["code"] for item in listed} == {
            "taxi", "transfer", "housekeeping", "reception", "maintenance"
        }
        assert _enabled(listed) == {"taxi"}
        assert set(listed[0]["title"]) == {"en", "ru", "uz"}

        on = await client.put(
            f"{SERVICES}/housekeeping", json={"is_enabled": True, "sort_order": 1},
            headers=csrf(client),
        )
        assert on.status_code == 200 and on.json()["is_enabled"] is True
        off = await client.put(f"{SERVICES}/taxi", json={"is_enabled": False}, headers=csrf(client))
        assert off.json()["is_enabled"] is False

        listed = (await client.get(SERVICES)).json()
        assert _enabled(listed) == {"housekeeping"}
        orders = {item["code"]: item["sort_order"] for item in listed}
        assert orders["housekeeping"] == 1
        assert [item["sort_order"] for item in listed] == sorted(orders.values())

        missing = await client.put(
            f"{SERVICES}/spa", json={"is_enabled": True}, headers=csrf(client)
        )
        assert missing.status_code == 404


async def test_services_are_per_hotel(make_hotel: MakeHotel, make_staff: MakeStaff) -> None:
    first, second = await make_hotel(), await make_hotel()
    admin_1 = await make_staff(first, role=StaffRole.HOTEL_ADMIN)
    admin_2 = await make_staff(second, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin_1) as client:
        await client.put(f"{SERVICES}/transfer", json={"is_enabled": True}, headers=csrf(client))
    async with logged_in(admin_2, ip="10.50.0.2") as client:
        assert _enabled((await client.get(SERVICES)).json()) == {"taxi"}

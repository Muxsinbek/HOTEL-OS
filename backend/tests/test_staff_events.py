"""Phase 7: SSE-поток дашборда (/api/v1/staff/events).

Поток читается через настоящий сервер (live_server): ASGI-транспорт httpx дочитывает
ответ до конца, а поток событий не кончается.
"""

import pytest

from app.modules.requests import router as requests_router
from app.modules.staff.models import StaffRole
from tests.conftest import (
    MakeHotel,
    MakeStaff,
    Tenants,
    csrf,
    guest_client,
    guest_csrf,
    idempotency,
    live_staff_client,
    logged_in,
)
from tests.test_guest_events import Events

EVENTS = "/api/v1/staff/events"
GUEST_REQUESTS = "/api/v1/guest/requests"
TAXI = {"destination": "Chorsu Bazaar", "passengers": 2}


async def _order_taxi(hotel) -> str:
    async with guest_client(hotel.active_token) as guest:
        response = await guest.post(
            GUEST_REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]


async def test_snapshot_holds_open_requests_of_own_hotel(
    live_server: str, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    fresh = await _order_taxi(hotel)

    async with (
        live_staff_client(live_server, reception) as client,
        client.stream("GET", EVENTS) as response,
    ):
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store, no-transform"
        [(event, data)] = await Events(response).read()

    assert event == "snapshot"
    ids = [item["id"] for item in data["requests"]]
    assert fresh in ids and str(hotel.request_id) in ids
    # Карточка дашборда приходит целиком: номер комнаты, услуга, исполнитель, оценка.
    card = next(item for item in data["requests"] if item["id"] == fresh)
    assert card["room_number"] == "101"
    assert card["service_code"] == "taxi"
    assert card["status"] == "new"
    assert card["assigned_staff_name"] is None
    assert card["payload"] == TAXI


async def test_new_request_arrives_without_reload(
    live_server: str, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)

    async with (
        live_staff_client(live_server, reception) as client,
        client.stream("GET", EVENTS) as response,
    ):
        events = Events(response)
        await events.read()                      # снимок
        created = await _order_taxi(hotel)
        [(event, data)] = await events.read()

    assert event == "request.created"
    assert data["request_id"] == created
    assert data["status"] == "new"


async def test_status_change_from_dashboard_reaches_the_stream(
    live_server: str, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await _order_taxi(hotel)

    async with (
        live_staff_client(live_server, reception) as client,
        client.stream("GET", EVENTS) as response,
    ):
        events = Events(response)
        await events.read()
        async with logged_in(reception, ip="10.110.0.1") as api:
            moved = await api.post(
                f"/api/v1/staff/requests/{request_id}/transitions",
                json={"to_status": "accepted"}, headers=csrf(api),
            )
            assert moved.status_code == 200
        [(event, data)] = await events.read()

    assert event == "request.status"
    assert (data["request_id"], data["status"]) == (request_id, "accepted")


async def test_stream_never_carries_another_hotel(
    live_server: str, tenants: Tenants, make_hotel: MakeHotel, make_staff: MakeStaff,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Отель берётся из сессии: подсунуть чужой параметром нельзя, и событий его нет."""
    mine = await make_hotel()
    other = await make_hotel()
    reception = await make_staff(mine, role=StaffRole.RECEPTION)
    monkeypatch.setattr(requests_router, "HEARTBEAT_SECONDS", 0.2)

    async with (
        live_staff_client(live_server, reception) as client,
        client.stream(
            "GET", EVENTS, params={"hotel_id": str(other.hotel_id)}
        ) as response,
    ):
        events = Events(response)
        [(_, snapshot)] = await events.read()
        assert all(item["id"] != str(other.request_id) for item in snapshot["requests"])

        foreign = await _order_taxi(other)        # заявка в чужом отеле
        mine_request = await _order_taxi(mine)
        frames = await events.read(2)             # ping'и и наше событие

    payloads = [data for _, data in frames if data]
    assert all(data.get("request_id") != foreign for data in payloads)
    assert any(data.get("request_id") == mine_request for data in payloads)


async def test_stream_requires_a_staff_session(live_server: str, make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        assert (await guest.get(EVENTS)).status_code == 401

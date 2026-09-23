"""Phase 6: SSE-поток гостя (/api/v1/guest/events).

Поток бесконечный, поэтому тесты читают ровно столько событий, сколько ждут, и
закрывают соединение: `_events` возвращает разобранные кадры и не ждёт конца ответа.
"""

import asyncio
import json
from typing import Any

import httpx
import pytest

from app.modules.guests import router as guests_router
from app.modules.staff.models import StaffRole
from tests.conftest import (
    MakeHotel,
    MakeStaff,
    csrf,
    guest_csrf,
    idempotency,
    live_guest_client,
    logged_in,
)

EVENTS = "/api/v1/guest/events"
REQUESTS = "/api/v1/guest/requests"
TAXI = {"destination": "Chorsu Bazaar", "passengers": 2}


Frame = tuple[str, dict[str, Any] | None]


class Events:
    """Читает SSE-кадры по одному, сохраняя позицию между вызовами.

    Второй раз по одному ответу httpx итерироваться не даёт, поэтому итератор
    и остаток буфера живут здесь.
    """

    def __init__(self, response: httpx.Response, *, timeout: float = 5.0) -> None:
        self._chunks = response.aiter_text()
        self._buffer = ""
        self._timeout = timeout

    async def read(self, count: int = 1) -> list[Frame]:
        frames: list[Frame] = []

        async def collect() -> None:
            while len(frames) < count:
                while "\n\n" in self._buffer:
                    raw, self._buffer = self._buffer.split("\n\n", 1)
                    frames.append(_parse(raw))
                    if len(frames) >= count:
                        return
                try:
                    self._buffer += await anext(self._chunks)
                except StopAsyncIteration:
                    raise AssertionError(
                        f"поток закрылся: {len(frames)} кадров из {count}, {frames}"
                    ) from None

        await asyncio.wait_for(collect(), self._timeout)
        return frames


def _parse(raw: str) -> Frame:
    if raw.startswith(":"):
        return "ping", None                      # heartbeat — SSE-комментарий
    fields = dict(line.split(": ", 1) for line in raw.splitlines() if ": " in line)
    return fields["event"], json.loads(fields["data"])


async def test_stream_opens_with_a_snapshot(live_server: str, make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with live_guest_client(live_server, hotel.active_token) as guest:
        created = (
            await guest.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
        ).json()
        async with guest.stream("GET", EVENTS) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            # no-transform: иначе gzip по пути (nginx, прокси Next) копит кадры
            # в буфере сжатия — в браузере поток «молчит», хотя curl его видит.
            assert response.headers["cache-control"] == "no-store, no-transform"
            [(event, data)] = await Events(response).read()

    assert event == "snapshot"
    assert data == {
        "requests": [
            {
                "request_id": created["id"], "number": created["number"],
                "status": "new", "service_code": "taxi",
            }
        ]
    }


async def test_status_change_reaches_the_guest(
    live_server: str, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    async with live_guest_client(live_server, hotel.active_token) as guest:
        created = (
            await guest.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
        ).json()

        async with guest.stream("GET", EVENTS) as response:
            events = Events(response)
            await events.read()                             # снимок
            async with logged_in(reception, ip="10.70.0.1") as client:
                moved = await client.post(
                    f"/api/v1/staff/requests/{created['id']}/transitions",
                    json={"to_status": "accepted"}, headers=csrf(client),
                )
                assert moved.status_code == 200
            [(event, data)] = await events.read()

    assert event == "request.status"
    assert data["request_id"] == created["id"] and data["status"] == "accepted"
    assert data["number"] == created["number"] and data["service_code"] == "taxi"


async def test_stream_carries_only_own_requests(
    live_server: str, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    """Сосед за стеной заказал такси — гостю об этом знать незачем."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    async with logged_in(admin, ip="10.71.0.1") as client:
        neighbour_token = (
            await client.post(
                f"/api/v1/admin/rooms/{hotel.room_ids[1]}/token", headers=csrf(client)
            )
        ).json()["token"]

    async with (
        live_guest_client(live_server, hotel.active_token) as guest,
        live_guest_client(live_server, neighbour_token) as neighbour,
    ):
        mine = (
            await guest.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
        ).json()
        theirs = (
            await neighbour.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(neighbour) | idempotency(),
            )
        ).json()

        async with guest.stream("GET", EVENTS) as response:
            events = Events(response)
            await events.read()                             # снимок
            async with logged_in(reception, ip="10.71.0.3") as client:
                for request_id in (theirs["id"], mine["id"]):
                    await client.post(
                        f"/api/v1/staff/requests/{request_id}/transitions",
                        json={"to_status": "in_progress"}, headers=csrf(client),
                    )
            [(event, data)] = await events.read()

    assert event == "request.status"
    assert data["request_id"] == mine["id"]                 # событие соседа не пришло


async def test_stream_sends_heartbeats(
    live_server: str, make_hotel: MakeHotel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Молчащее соединение режут прокси и мобильный NAT."""
    hotel = await make_hotel()
    monkeypatch.setattr(guests_router, "HEARTBEAT_SECONDS", 0.1)
    async with (
        live_guest_client(live_server, hotel.active_token) as guest,
        guest.stream("GET", EVENTS) as response,
    ):
        frames = await Events(response).read(3)
    assert frames[0][0] == "snapshot"
    assert [event for event, _ in frames[1:]] == ["ping", "ping"]


async def test_stream_closes_after_checkout(
    live_server: str, make_hotel: MakeHotel, make_staff: MakeStaff,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    monkeypatch.setattr(guests_router, "HEARTBEAT_SECONDS", 0.1)
    async with (
        live_guest_client(live_server, hotel.active_token) as guest,
        guest.stream("GET", EVENTS) as response,
    ):
        events = Events(response)
        await events.read()                                 # снимок
        async with logged_in(reception, ip="10.72.0.1") as client:
            await client.post(
                f"/api/v1/staff/rooms/{hotel.room_ids[0]}/checkout", headers=csrf(client)
            )
        frames = await events.read()

    assert frames[-1] == ("closed", {"reason": "session_ended"})


async def test_stream_closes_at_max_age(
    live_server: str, make_hotel: MakeHotel, monkeypatch: pytest.MonkeyPatch
) -> None:
    hotel = await make_hotel()
    monkeypatch.setattr(guests_router, "HEARTBEAT_SECONDS", 0.1)
    monkeypatch.setattr(guests_router, "MAX_STREAM_SECONDS", 0.0)
    async with (
        live_guest_client(live_server, hotel.active_token) as guest,
        guest.stream("GET", EVENTS) as response,
    ):
        frames = await Events(response).read(2)
    assert frames[-1] == ("closed", {"reason": "max_age"})


async def test_stream_needs_a_guest_session(client: httpx.AsyncClient) -> None:
    assert (await client.get(EVENTS)).status_code == 401

"""Phase 5: гостевая сессия по QR и создание заявок (/api/v1/guest/**)."""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.security import hash_opaque_token
from app.modules.staff.models import StaffRole
from tests.conftest import (
    MakeHotel,
    MakeStaff,
    TenantData,
    Tenants,
    api_client,
    csrf,
    db_execute,
    guest_client,
    guest_csrf,
    idempotency,
    logged_in,
)

SESSIONS = "/api/v1/guest/sessions"
REQUESTS = "/api/v1/guest/requests"
TAXI = {"destination": "Chorsu Bazaar", "passengers": 2}


def _cookie_attrs(response, name: str) -> set[str]:
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{name}="):
            return {part.strip().lower() for part in header.split(";")[1:]}
    raise AssertionError(f"cookie {name} not set")


def _replace_csrf_cookie(client, value: str) -> str:
    """Меняет hg_csrf в jar (в том же домене) и возвращает прежнее значение."""
    cookie = next(c for c in client.cookies.jar if c.name == "hg_csrf")
    previous, domain = cookie.value, cookie.domain
    client.cookies.delete("hg_csrf", domain=domain)
    client.cookies.set("hg_csrf", value, domain=domain)
    return previous


async def _issue_token(hotel: TenantData, make_staff: MakeStaff, room_id) -> str:
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin, ip="10.81.0.1") as client:
        response = await client.post(
            f"/api/v1/admin/rooms/{room_id}/token", headers=csrf(client)
        )
    return response.json()["token"]


# ── Сессия ──────────────────────────────────────────────────────


async def test_scan_starts_session(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with api_client() as client:
        response = await client.post(SESSIONS, json={"token": hotel.active_token})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["hotel"]["name"] == f"Hotel {hotel.slug}"
    assert body["room"]["number"] == "101"
    assert body["session"]["locale"] == "ru"

    assert {"httponly", "samesite=strict", "path=/"} <= _cookie_attrs(response, "hg_session")
    assert "httponly" not in _cookie_attrs(response, "hg_csrf")

    async with guest_client(hotel.active_token) as guest:
        me = await guest.get("/api/v1/guest/me")
        assert me.status_code == 200
        assert me.json()["room"]["number"] == "101"


@pytest.mark.parametrize("kind", ["revoked", "unknown", "inactive_hotel"])
async def test_invalid_qr_is_rejected(
    tenants: Tenants, make_hotel: MakeHotel, kind: str
) -> None:
    hotel = await make_hotel()
    token = {
        "revoked": hotel.revoked_token,
        "unknown": "totally-unknown-token-value",
        "inactive_hotel": tenants.c_inactive.active_token,
    }[kind]
    async with api_client() as client:
        response = await client.post(SESSIONS, json={"token": token})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_qr"
    assert "set-cookie" not in response.headers


async def test_rescan_keeps_session_and_extends_it(
    make_hotel: MakeHotel, migrator_engine: AsyncEngine
) -> None:
    """Иначе гость, пересканировавший QR, терял бы список своих заявок."""
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        session_hash = hash_opaque_token(guest.cookies["hg_session"])
        created = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert created.status_code == 201

        # Состарим сессию: тогда продление видно однозначно, без гонки с часами.
        await db_execute(
            migrator_engine, hotel.hotel_id,
            "UPDATE guest_sessions SET expires_at = now() + interval '1 hour' "
            "WHERE session_hash = :hash",
            {"hash": session_hash},
        )
        first = await guest.post(SESSIONS, json={"token": hotel.active_token, "locale": "en"})
        assert first.status_code == 200
        assert first.json()["session"]["locale"] == "en"
        mine = (await guest.get(REQUESTS)).json()
        assert [r["id"] for r in mine] == [created.json()["id"]]

    [(extended,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT expires_at > now() + interval '23 hours' FROM guest_sessions "
        "WHERE session_hash = :hash",
        {"hash": session_hash},
    )
    assert extended                           # скан продлил срок, а не оставил доживать час

    [(sessions,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT count(*) FROM guest_sessions WHERE room_id = :room AND revoked_at IS NULL "
        "AND expires_at > now()",
        {"room": hotel.room_ids[0]},
    )
    assert sessions == 2                      # фикстурная и эта: новой не завели


async def test_scanning_another_room_starts_new_session(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    other_token = await _issue_token(hotel, make_staff, hotel.room_ids[1])
    async with guest_client(hotel.active_token) as guest:
        await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert len((await guest.get(REQUESTS)).json()) == 1
        moved = await guest.post(SESSIONS, json={"token": other_token})
        assert moved.json()["room"]["number"] == "102"
        assert (await guest.get(REQUESTS)).json() == []      # другая сессия — чужих заявок нет


async def test_guest_services_are_only_enabled_ones(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()                # в фикстуре включено только такси
    async with guest_client(hotel.active_token) as guest:
        services = (await guest.get("/api/v1/guest/services")).json()
    assert [s["code"] for s in services] == ["taxi"]
    assert set(services[0]["title"]) == {"en", "ru", "uz"}
    assert services[0]["form_schema"]["required"] == ["destination"]


# ── Создание заявок ─────────────────────────────────────────────


async def test_create_request(make_hotel: MakeHotel, migrator_engine: AsyncEngine) -> None:
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        response = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "new" and body["service_code"] == "taxi"
        assert body["payload"] == TAXI and body["locale"] == "ru"
        assert body["number"] >= 1

        detail = (await guest.get(f"{REQUESTS}/{body['id']}")).json()
        assert [h["status"] for h in detail["history"]] == ["new"]

    events = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT event_type, actor_type FROM request_events WHERE request_id = :id",
        {"id": body["id"]},
    )
    assert events == [("created", "guest")]


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"service_code": "taxi", "payload": {}}, "invalid_payload"),
        ({"service_code": "taxi", "payload": {"destination": "A", "passengers": 99}},
         "invalid_payload"),
        ({"service_code": "taxi", "payload": {"destination": "A", "pickup_time": "tomorrow"}},
         "invalid_payload"),
        ({"service_code": "transfer", "payload": {}}, "service_unavailable"),
        ({"service_code": "unknown", "payload": {}}, "service_unavailable"),
    ],
)
async def test_create_request_rejects_bad_input(
    make_hotel: MakeHotel, payload: dict, code: str
) -> None:
    hotel = await make_hotel()               # включено только такси
    async with guest_client(hotel.active_token) as guest:
        response = await guest.post(
            REQUESTS, json=payload, headers=guest_csrf(guest) | idempotency()
        )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code


async def test_pickup_time_needs_a_timezone(make_hotel: MakeHotel) -> None:
    """«Такси в 06:30» без зоны — это разное время для гостя и для отеля."""
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        naive = await guest.post(
            REQUESTS,
            json={
                "service_code": "taxi",
                "payload": TAXI | {"pickup_time": "2026-09-24T06:30:00"},
            },
            headers=guest_csrf(guest) | idempotency(),
        )
        assert naive.status_code == 422
        assert naive.json()["error"]["code"] == "invalid_payload"

        aware = await guest.post(
            REQUESTS,
            json={
                "service_code": "taxi",
                "payload": TAXI | {"pickup_time": "2026-09-24T06:30:00+05:00"},
            },
            headers=guest_csrf(guest) | idempotency(),
        )
        assert aware.status_code == 201, aware.text


async def test_idempotency_key_is_required(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        without = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI}, headers=guest_csrf(guest)
        )
        assert without.status_code == 400
        assert without.json()["error"]["code"] == "idempotency_key_required"
        short = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency("abc"),
        )
        assert short.status_code == 400


async def test_repeat_with_same_key_returns_the_same_request(
    make_hotel: MakeHotel, migrator_engine: AsyncEngine
) -> None:
    """Мобильная сеть моргнула, клиент повторил — второго такси быть не должно."""
    hotel = await make_hotel()
    key = idempotency()
    async with guest_client(hotel.active_token) as guest:
        first = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | key,
        )
        again = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | key,
        )
        assert again.status_code == 201
        assert again.json()["id"] == first.json()["id"]
        assert again.headers["idempotent-replayed"] == "true"

        reused = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": {"destination": "Airport"}},
            headers=guest_csrf(guest) | key,
        )
        assert reused.status_code == 422
        assert reused.json()["error"]["code"] == "idempotency_key_reused"
        assert len((await guest.get(REQUESTS)).json()) == 1

    [(events,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT count(*) FROM request_events WHERE request_id = :id", {"id": first.json()["id"]},
    )
    assert events == 1


async def test_parallel_duplicates_create_one_request(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    key = idempotency()
    async with guest_client(hotel.active_token) as guest:
        responses = await asyncio.gather(
            *(
                guest.post(
                    REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                    headers=guest_csrf(guest) | key,
                )
                for _ in range(5)
            )
        )
        assert {r.status_code for r in responses} == {201}
        assert len({r.json()["id"] for r in responses}) == 1
        assert len((await guest.get(REQUESTS)).json()) == 1


async def test_numbers_are_sequential_per_hotel(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        numbers = []
        for _ in range(3):
            response = await guest.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
            numbers.append(response.json()["number"])
    assert numbers == [2, 3, 4]               # #1 — заявка из фикстуры отеля


# ── Изоляция и защита ───────────────────────────────────────────


async def test_guest_sees_only_own_requests(
    tenants: Tenants, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    other_token = await _issue_token(hotel, make_staff, hotel.room_ids[1])
    async with guest_client(hotel.active_token) as first:
        mine = await first.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(first) | idempotency(),
        )
        request_id = mine.json()["id"]
    async with guest_client(other_token, ip="10.80.0.2") as neighbour:
        assert (await neighbour.get(REQUESTS)).json() == []
        assert (await neighbour.get(f"{REQUESTS}/{request_id}")).status_code == 404
        cancel = await neighbour.post(
            f"{REQUESTS}/{request_id}/cancel", headers=guest_csrf(neighbour)
        )
        assert cancel.status_code == 404
    async with guest_client(tenants.a.active_token, ip="10.80.0.3") as other_hotel:
        assert (await other_hotel.get(f"{REQUESTS}/{request_id}")).status_code == 404


async def test_guest_cancel_rules(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    async with guest_client(hotel.active_token) as guest:
        first = (
            await guest.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
        ).json()
        cancelled = await guest.post(f"{REQUESTS}/{first['id']}/cancel", headers=guest_csrf(guest))
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["closed_at"] is not None
        again = await guest.post(f"{REQUESTS}/{first['id']}/cancel", headers=guest_csrf(guest))
        assert again.status_code == 200                    # повтор — no-op

        second = (
            await guest.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
        ).json()
        async with logged_in(staff, ip="10.82.0.1") as reception:
            await reception.post(
                f"/api/v1/staff/requests/{second['id']}/transitions",
                json={"to_status": "in_progress"}, headers=csrf(reception),
            )
        late = await guest.post(f"{REQUESTS}/{second['id']}/cancel", headers=guest_csrf(guest))
        assert late.status_code == 409                     # такси уже едет
        assert late.json()["error"]["code"] == "invalid_transition"

    [(events,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT count(*) FROM request_events WHERE request_id = :id AND to_status = 'cancelled'",
        {"id": first["id"]},
    )
    assert events == 1                                     # второй отмены не записали


async def test_guest_mutations_need_csrf_and_are_rate_limited(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        without_csrf = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI}, headers=idempotency()
        )
        assert without_csrf.status_code == 403
        assert without_csrf.json()["error"]["code"] == "csrf_failed"

        # Подменить обе половины double-submit мало: токен подписан ключом сервера.
        issued = _replace_csrf_cookie(guest, "forged-csrf-token")
        forged = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert forged.status_code == 403
        assert forged.json()["error"]["code"] == "csrf_failed"
        _replace_csrf_cookie(guest, issued)

        for _ in range(10):
            response = await guest.post(
                REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
            assert response.status_code == 201
        limited = await guest.post(
            REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert limited.status_code == 429


async def test_guest_and_staff_sessions_do_not_cross(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel)
    async with guest_client(hotel.active_token) as guest:
        assert (await guest.get("/api/v1/staff/requests")).status_code == 401
        assert (await guest.get("/api/v1/auth/me")).status_code == 401
    async with logged_in(staff, ip="10.83.0.1") as reception:
        assert (await reception.get("/api/v1/guest/me")).status_code == 401
        assert (await reception.get(REQUESTS)).status_code == 401


async def test_revoking_qr_kills_the_guest_session(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with guest_client(hotel.active_token) as guest:
        assert (await guest.get("/api/v1/guest/me")).status_code == 200
        async with logged_in(admin, ip="10.84.0.1") as client:
            revoked = await client.delete(
                f"/api/v1/admin/rooms/{hotel.room_ids[0]}/token", headers=csrf(client)
            )
            assert revoked.status_code == 204
        response = await guest.get("/api/v1/guest/me")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "not_authenticated"


async def test_unknown_request_id_is_not_found(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        assert (await guest.get(f"{REQUESTS}/{uuid4()}")).status_code == 404

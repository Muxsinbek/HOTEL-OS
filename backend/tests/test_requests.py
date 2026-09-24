"""Phase 5: заявки — state machine, валидация payload и ручки персонала."""

from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.errors import NotFound
from app.core.ids import uuid7
from app.core.tenancy import TenantContext
from app.db.session import SharedDatabaseRouter, tenant_session
from app.modules.requests import service
from app.modules.requests.models import ActorType, Request
from app.modules.requests.models import RequestStatus as S
from app.modules.requests.payload import InvalidPayload, validate_payload
from app.modules.requests.state import (
    GUEST_TRANSITIONS,
    STAFF_TRANSITIONS,
    InvalidTransition,
    check_transition,
)
from app.modules.staff.models import StaffRole
from tests.conftest import (
    MakeHotel,
    MakeStaff,
    StaffAccount,
    TenantData,
    Tenants,
    csrf,
    db_execute,
    guest_client,
    guest_csrf,
    idempotency,
    logged_in,
)

STAFF_REQUESTS = "/api/v1/staff/requests"
GUEST_REQUESTS = "/api/v1/guest/requests"
TAXI = {"destination": "Chorsu Bazaar", "passengers": 2}


async def _guest_request(hotel: TenantData) -> str:
    """Заявка гостя из номера 101 → её id."""
    async with guest_client(hotel.active_token) as guest:
        response = await guest.post(
            GUEST_REQUESTS, json={"service_code": "taxi", "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]


async def _issue_token(hotel: TenantData, make_staff: MakeStaff, room_id) -> str:
    """QR соседнего номера — чтобы прийти к заявке чужой гостевой сессией."""
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin, ip="10.96.0.9") as client:
        response = await client.post(
            f"/api/v1/admin/rooms/{room_id}/token", headers=csrf(client)
        )
    return response.json()["token"]


async def _transition(
    staff: StaffAccount, request_id: str, to_status: str, ip: str = "10.90.0.1", **extra
):
    async with logged_in(staff, ip=ip) as client:
        return await client.post(
            f"{STAFF_REQUESTS}/{request_id}/transitions",
            json={"to_status": to_status, **extra}, headers=csrf(client),
        )


# ── State machine (без БД) ──────────────────────────────────────


@pytest.mark.parametrize(
    ("table", "current", "target"),
    [
        (STAFF_TRANSITIONS, S.NEW, S.ACCEPTED),
        (STAFF_TRANSITIONS, S.NEW, S.IN_PROGRESS),     # полотенца несут сразу
        (STAFF_TRANSITIONS, S.NEW, S.DONE),
        (STAFF_TRANSITIONS, S.NEW, S.CANCELLED),
        (STAFF_TRANSITIONS, S.ACCEPTED, S.IN_PROGRESS),
        (STAFF_TRANSITIONS, S.IN_PROGRESS, S.DONE),
        (GUEST_TRANSITIONS, S.NEW, S.CANCELLED),
        (GUEST_TRANSITIONS, S.ACCEPTED, S.CANCELLED),
    ],
)
def test_allowed_transitions(table, current: S, target: S) -> None:
    assert check_transition(table, current, target) is True


@pytest.mark.parametrize(
    ("table", "current", "target"),
    [
        (STAFF_TRANSITIONS, S.DONE, S.ACCEPTED),       # конечные статусы не открываются
        (STAFF_TRANSITIONS, S.DONE, S.CANCELLED),
        (STAFF_TRANSITIONS, S.CANCELLED, S.IN_PROGRESS),
        (STAFF_TRANSITIONS, S.IN_PROGRESS, S.ACCEPTED),  # назад по цепочке нельзя
        (STAFF_TRANSITIONS, S.ACCEPTED, S.NEW),
        (GUEST_TRANSITIONS, S.IN_PROGRESS, S.CANCELLED),  # такси уже едет
        (GUEST_TRANSITIONS, S.NEW, S.DONE),               # «выполнено» ставит только персонал
        (GUEST_TRANSITIONS, S.DONE, S.CANCELLED),
    ],
)
def test_forbidden_transitions(table, current: S, target: S) -> None:
    with pytest.raises(InvalidTransition) as raised:
        check_transition(table, current, target)
    details = raised.value.details
    assert details["from"] == current.value and details["to"] == target.value
    assert target.value not in details["allowed"]


@pytest.mark.parametrize("table", [STAFF_TRANSITIONS, GUEST_TRANSITIONS])
@pytest.mark.parametrize("status", list(S))
def test_same_status_is_a_noop_not_an_error(table, status: S) -> None:
    """Двойной клик и ретрай после таймаута не должны быть ошибкой."""
    assert check_transition(table, status, status) is False


def test_every_status_has_a_row_in_both_tables() -> None:
    assert set(STAFF_TRANSITIONS) == set(GUEST_TRANSITIONS) == set(S)
    # Гость не может больше персонала — иначе через гостевую ручку обойдут правила.
    for status in S:
        assert GUEST_TRANSITIONS[status] <= STAFF_TRANSITIONS[status]


# ── Валидация payload (без БД) ──────────────────────────────────


def test_oversized_payload_is_rejected_before_validation() -> None:
    """Схема услуги может не ограничивать длину строк — 4 КиБ ограничивает всегда."""
    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
    with pytest.raises(InvalidPayload) as raised:
        validate_payload(schema, {"text": "ы" * 5000})     # 10 000 байт в UTF-8
    assert raised.value.details["errors"] == [{"path": "", "message": "payload is too large"}]
    validate_payload(schema, {"text": "ы" * 100})          # обычный размер проходит


@pytest.mark.parametrize(
    "value",
    ["2026-09-24T06:30:00", "2026-09-24 06:30", "tomorrow", "2026-09-24T06:30:00+05:00 "],
)
def test_datetime_without_offset_is_rejected(value: str) -> None:
    schema = {
        "type": "object",
        "properties": {"when": {"type": "string", "format": "date-time"}},
    }
    with pytest.raises(InvalidPayload):
        validate_payload(schema, {"when": value})


def test_datetime_with_offset_is_accepted() -> None:
    schema = {
        "type": "object",
        "properties": {"when": {"type": "string", "format": "date-time"}},
    }
    validate_payload(schema, {"when": "2026-09-24T06:30:00+05:00"})
    validate_payload(schema, {"when": "2026-09-24T01:30:00Z"})


# ── Лента ресепшена ─────────────────────────────────────────────


async def test_open_scope_shows_oldest_first(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    fresh = await _guest_request(hotel)

    async with logged_in(staff, ip="10.91.0.1") as client:
        rows = (await client.get(STAFF_REQUESTS)).json()
    # Фикстурная заявка №1 старше — ресепшен разбирает её первой.
    assert [r["id"] for r in rows] == [str(hotel.request_id), fresh]
    assert [r["number"] for r in rows] == [1, 2]
    assert rows[0]["room_number"] == "101"
    assert rows[0]["service_code"] == "taxi"
    assert set(rows[0]["service_title"]) == {"en", "ru", "uz"}


async def test_scopes_split_open_and_closed(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    closed = await _guest_request(hotel)
    assert (await _transition(staff, closed, "done")).status_code == 200

    async with logged_in(staff, ip="10.91.0.2") as client:
        open_ids = [r["id"] for r in (await client.get(STAFF_REQUESTS)).json()]
        closed_rows = (await client.get(STAFF_REQUESTS, params={"scope": "closed"})).json()
        every = await client.get(STAFF_REQUESTS, params={"scope": "all"})
        all_ids = [r["id"] for r in every.json()]
        limited = (await client.get(STAFF_REQUESTS, params={"scope": "all", "limit": 1})).json()
        bad = await client.get(STAFF_REQUESTS, params={"scope": "archived"})

    assert open_ids == [str(hotel.request_id)]
    assert [r["id"] for r in closed_rows] == [closed]
    assert closed_rows[0]["closed_at"] is not None
    assert all_ids == [closed, str(hotel.request_id)]   # «все» — новые сверху
    assert len(limited) == 1
    assert bad.status_code == 422


async def test_detail_shows_the_event_trail(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await _guest_request(hotel)
    accepted = await _transition(staff, request_id, "accepted", comment="Такси вызвано")
    assert accepted.status_code == 200

    async with logged_in(staff, ip="10.91.0.3") as client:
        detail = (await client.get(f"{STAFF_REQUESTS}/{request_id}")).json()

    assert detail["status"] == "accepted"
    assert detail["assigned_staff_id"] == str(staff.id)
    assert [(e["event_type"], e["to_status"]) for e in detail["events"]] == [
        ("created", "new"), ("status_changed", "accepted")
    ]
    created, changed = detail["events"]
    assert created["actor_type"] == "guest" and created["actor_name"] is None
    assert changed["actor_type"] == "staff" and changed["actor_name"] == "Test reception"
    assert changed["from_status"] == "new"
    assert changed["data"] == {"comment": "Такси вызвано"}


# ── Смена статуса ───────────────────────────────────────────────


async def test_accept_assigns_the_first_staff_member(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    """Исполнитель — тот, кто взял заявку; следующий статус его не перебивает."""
    hotel = await make_hotel()
    first = await make_staff(hotel, role=StaffRole.RECEPTION)
    second = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    request_id = await _guest_request(hotel)

    accepted = await _transition(first, request_id, "accepted")
    assert accepted.status_code == 200
    assert accepted.json()["assigned_staff_id"] == str(first.id)

    progressed = await _transition(second, request_id, "in_progress", ip="10.92.0.1")
    assert progressed.json()["assigned_staff_id"] == str(first.id)


async def test_repeating_the_same_status_writes_no_event(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await _guest_request(hotel)

    assert (await _transition(staff, request_id, "accepted")).status_code == 200
    again = await _transition(staff, request_id, "accepted")
    assert again.status_code == 200
    assert again.json()["status"] == "accepted"

    [(events,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT count(*) FROM request_events WHERE request_id = :id AND to_status = 'accepted'",
        {"id": request_id},
    )
    assert events == 1


async def test_closed_requests_do_not_reopen(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await _guest_request(hotel)
    assert (await _transition(staff, request_id, "done")).status_code == 200

    reopened = await _transition(staff, request_id, "in_progress")
    assert reopened.status_code == 409
    body = reopened.json()["error"]
    assert body["code"] == "invalid_transition"
    assert body["details"] == {"from": "done", "to": "in_progress", "allowed": []}


async def test_transition_requires_csrf_and_a_session(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await _guest_request(hotel)

    async with logged_in(staff, ip="10.93.0.1") as client:
        without_csrf = await client.post(
            f"{STAFF_REQUESTS}/{request_id}/transitions", json={"to_status": "accepted"}
        )
        assert without_csrf.status_code == 403
        assert without_csrf.json()["error"]["code"] == "csrf_failed"

        unknown_status = await client.post(
            f"{STAFF_REQUESTS}/{request_id}/transitions",
            json={"to_status": "almost_done"}, headers=csrf(client),
        )
        assert unknown_status.status_code == 422


# ── Изоляция ────────────────────────────────────────────────────


async def test_staff_never_sees_another_hotel(
    tenants: Tenants, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    stranger = await make_staff(tenants.b, role=StaffRole.HOTEL_ADMIN)
    request_id = await _guest_request(hotel)

    async with logged_in(stranger, ip="10.94.0.1") as client:
        listed = (await client.get(STAFF_REQUESTS, params={"scope": "all"})).json()
        assert request_id not in [r["id"] for r in listed]
        assert (await client.get(f"{STAFF_REQUESTS}/{request_id}")).status_code == 404
        hijack = await client.post(
            f"{STAFF_REQUESTS}/{request_id}/transitions",
            json={"to_status": "cancelled"}, headers=csrf(client),
        )
        assert hijack.status_code == 404

    # Своя заявка не тронута.
    async with logged_in(staff, ip="10.94.0.2") as client:
        assert (await client.get(f"{STAFF_REQUESTS}/{request_id}")).json()["status"] == "new"


async def test_guest_transition_is_scoped_to_its_own_session(
    make_hotel: MakeHotel, migrator_engine: AsyncEngine
) -> None:
    """Проверка на уровне сервиса: наружу чужую заявку прячет ещё и сериализация
    ответа, поэтому по коду ответа эту границу не увидеть."""
    hotel = await make_hotel()
    request_id = UUID(await _guest_request(hotel))
    router = SharedDatabaseRouter(migrator_engine)
    async with tenant_session(TenantContext(hotel.hotel_id), router) as session:
        with pytest.raises(NotFound):
            await service.transition(
                session, request_id=request_id, target=S.CANCELLED,
                actor_type=ActorType.GUEST,
                guest_session_id=uuid7(),          # сессия другого гостя
            )
        updated, changed = await service.transition(
            session, request_id=request_id, target=S.CANCELLED,
            actor_type=ActorType.GUEST,
            guest_session_id=(await session.get(Request, request_id)).guest_session_id,
        )
        assert changed and updated.status is S.CANCELLED


async def test_requests_need_a_staff_session(make_hotel: MakeHotel) -> None:
    hotel = await make_hotel()
    async with guest_client(hotel.active_token) as guest:
        assert (await guest.get(STAFF_REQUESTS)).status_code == 401
        assert (
            await guest.post(
                f"{STAFF_REQUESTS}/{hotel.request_id}/transitions", json={"to_status": "done"}
            )
        ).status_code == 401


# ── Сквозной сценарий ───────────────────────────────────────────


async def test_end_to_end_qr_to_done(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    """Админ печатает QR → гость сканирует и заказывает такси → ресепшен ведёт заявку
    до «выполнено» → гость видит историю. Это и есть Phase 5 целиком."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)

    async with logged_in(admin, ip="10.95.0.1") as client:
        issued = await client.post(
            f"/api/v1/admin/rooms/{hotel.room_ids[1]}/token", headers=csrf(client)
        )
        assert issued.status_code == 200, issued.text
        token = issued.json()["token"]

    async with guest_client(token, ip="10.95.0.2") as guest:
        context = (await guest.get("/api/v1/guest/me")).json()
        assert context["room"]["number"] == "102"
        services = (await guest.get("/api/v1/guest/services")).json()
        assert [s["code"] for s in services] == ["taxi"]

        created = await guest.post(
            GUEST_REQUESTS, json={"service_code": services[0]["code"], "payload": TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert created.status_code == 201
        request_id = created.json()["id"]

        async with logged_in(reception, ip="10.95.0.3") as client:
            feed = (await client.get(STAFF_REQUESTS)).json()
            assert request_id in [r["id"] for r in feed]
            for status_ in ("accepted", "in_progress", "done"):
                moved = await client.post(
                    f"{STAFF_REQUESTS}/{request_id}/transitions",
                    json={"to_status": status_}, headers=csrf(client),
                )
                assert moved.status_code == 200, moved.text
                assert moved.json()["status"] == status_

            # Выполненная заявка уходит из ленты «открытые».
            assert request_id not in [r["id"] for r in (await client.get(STAFF_REQUESTS)).json()]

        detail = (await guest.get(f"{GUEST_REQUESTS}/{request_id}")).json()
        assert detail["status"] == "done" and detail["closed_at"] is not None
        assert [h["status"] for h in detail["history"]] == [
            "new", "accepted", "in_progress", "done"
        ]
        late = await guest.post(
            f"{GUEST_REQUESTS}/{request_id}/cancel", headers=guest_csrf(guest)
        )
        assert late.status_code == 409          # отменять выполненное уже поздно

    [(assigned,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT assigned_staff_id FROM requests WHERE id = :id", {"id": request_id},
    )
    assert assigned == reception.id


# ── Оценка закрытой заявки ──────────────────────────────────────


async def test_guest_rates_a_closed_request(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    async with guest_client(hotel.active_token) as guest:
        created = (
            await guest.post(
                GUEST_REQUESTS, json={"service_code": "taxi", "payload": TAXI},
                headers=guest_csrf(guest) | idempotency(),
            )
        ).json()
        url = f"{GUEST_REQUESTS}/{created['id']}/feedback"

        early = await guest.post(url, json={"rating": "up"}, headers=guest_csrf(guest))
        assert early.status_code == 409                    # заявка ещё в работе
        assert early.json()["error"]["code"] == "request_still_open"

        assert (await _transition(staff, created["id"], "done")).status_code == 200
        rated = await guest.post(url, json={"rating": "up"}, headers=guest_csrf(guest))
        assert rated.status_code == 200, rated.text
        assert rated.json()["feedback"] == "up"
        assert (await guest.get(f"{GUEST_REQUESTS}/{created['id']}")).json()["feedback"] == "up"

        again = await guest.post(url, json={"rating": "down"}, headers=guest_csrf(guest))
        assert again.status_code == 409                    # переголосовать нельзя
        assert again.json()["error"]["code"] == "feedback_already_given"

        assert (
            await guest.post(url, json={"rating": "meh"}, headers=guest_csrf(guest))
        ).status_code == 422

    events = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT event_type, actor_type, data->>'feedback' FROM request_events "
        "WHERE request_id = :id AND data ? 'feedback'",
        {"id": created["id"]},
    )
    assert events == [("comment", "guest", "up")]


async def test_feedback_is_scoped_to_the_guest(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    staff = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await _guest_request(hotel)
    assert (await _transition(staff, request_id, "cancelled")).status_code == 200

    other_token = await _issue_token(hotel, make_staff, hotel.room_ids[1])
    async with guest_client(other_token, ip="10.96.0.1") as neighbour:
        stranger = await neighbour.post(
            f"{GUEST_REQUESTS}/{request_id}/feedback",
            json={"rating": "down"}, headers=guest_csrf(neighbour),
        )
        assert stranger.status_code == 404
        assert (
            await neighbour.post(
                f"{GUEST_REQUESTS}/{uuid7()}/feedback",
                json={"rating": "up"}, headers=guest_csrf(neighbour),
            )
        ).status_code == 404

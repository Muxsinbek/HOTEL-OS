"""Phase 4: номера, QR-токены и PDF с табличками (/api/v1/admin/rooms)."""

import io
import re
from uuid import uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.security import hash_opaque_token
from app.db.redis import redis
from app.db.resolvers import resolve_guest_session, resolve_room_token
from app.db.session import SessionFactory
from app.modules.rooms import print_jobs
from app.modules.rooms.service import InvalidRoomNumbers, derive_floor, parse_room_numbers
from app.modules.staff.models import StaffRole
from tests.conftest import MakeHotel, MakeStaff, Tenants, csrf, db_execute, logged_in

ROOMS = "/api/v1/admin/rooms"
TOKEN_IN_URL = re.compile(r"/g/([A-Za-z0-9_-]{22})")


async def _room_of(token: str):
    async with SessionFactory() as session:
        match = await resolve_room_token(session, hash_opaque_token(token))
    return match.room_id if match else None


def _pdf_tokens(pdf: bytes) -> tuple[int, list[str]]:
    reader = PdfReader(io.BytesIO(pdf))
    text = "\n".join(page.extract_text() for page in reader.pages)
    return len(reader.pages), TOKEN_IN_URL.findall(text)


# ── Разбор диапазонов ───────────────────────────────────────────


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("101-103", ["101", "102", "103"]),
        ("101–103, 201", ["101", "102", "103", "201"]),     # длинное тире
        ("A01-A03", ["A01", "A02", "A03"]),                 # ведущие нули
        ("A1-3", ["A1", "A2", "A3"]),                       # префикс справа можно опустить
        ("101, 101-102\n102", ["101", "102"]),               # повторы убираются
        ("  305 ; Villa 2 ", ["305", "Villa 2"]),
        ("A-12", ["A-12"]),                                 # не диапазон
    ],
)
def test_parse_room_numbers(spec: str, expected: list[str]) -> None:
    assert parse_room_numbers(spec) == expected


@pytest.mark.parametrize(
    ("spec", "reason"),
    [("120-101", "range_reversed"), ("1-600", "too_many"), ("!!", "invalid"), (" , ", "empty")],
)
def test_parse_room_numbers_rejects(spec: str, reason: str) -> None:
    with pytest.raises(InvalidRoomNumbers) as exc:
        parse_room_numbers(spec)
    assert exc.value.details["reason"] == reason


def test_derive_floor() -> None:
    assert [derive_floor(n) for n in ("305", "1204", "12", "A-12")] == [3, 12, None, None]


# ── CRUD ────────────────────────────────────────────────────────


async def test_bulk_create_skips_existing_and_derives_floor(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        response = await client.post(
            f"{ROOMS}/bulk", json={"numbers": "201–203, 101"}, headers=csrf(client)
        )
        assert response.status_code == 201, response.text
        body = response.json()
        assert [r["number"] for r in body["created"]] == ["201", "202", "203"]
        assert {r["floor"] for r in body["created"]} == {2}
        assert body["skipped"] == ["101"]

        bad = await client.post(f"{ROOMS}/bulk", json={"numbers": "9-1"}, headers=csrf(client))
        assert bad.status_code == 422
        assert bad.json()["error"]["code"] == "invalid_room_numbers"

        listed = (await client.get(ROOMS)).json()
        assert [r["number"] for r in listed] == ["101", "102", "201", "202", "203"]
        assert [r["qr_issued_at"] is not None for r in listed] == [True] + [False] * 4


async def test_create_rename_and_conflicts(make_hotel: MakeHotel, make_staff: MakeStaff) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        created = await client.post(
            ROOMS, json={"number": "Villa 1", "floor": 0}, headers=csrf(client)
        )
        assert created.status_code == 201
        room_id = created.json()["id"]
        duplicate = await client.post(ROOMS, json={"number": "101"}, headers=csrf(client))
        assert duplicate.status_code == 409

        renamed = await client.patch(
            f"{ROOMS}/{room_id}", json={"number": "Villa 2", "floor": None}, headers=csrf(client)
        )
        assert renamed.json()["number"] == "Villa 2" and renamed.json()["floor"] is None
        clash = await client.patch(
            f"{ROOMS}/{room_id}", json={"number": "101"}, headers=csrf(client)
        )
        assert clash.status_code == 409


async def test_deactivating_room_kills_qr_and_guest_sessions(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    assert await _room_of(hotel.active_token) == hotel.room_ids[0]
    async with logged_in(admin) as client:
        response = await client.patch(
            f"{ROOMS}/{hotel.room_ids[0]}", json={"is_active": False}, headers=csrf(client)
        )
        assert response.status_code == 200
        assert response.json()["is_active"] is False
    assert await _room_of(hotel.active_token) is None
    async with SessionFactory() as session:
        assert await resolve_guest_session(session, hash_opaque_token(hotel.active_session)) is None


async def test_delete_only_rooms_without_history(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        # 101 — с гостевыми сессиями и заявкой: удалить нельзя, только деактивировать.
        response = await client.delete(f"{ROOMS}/{hotel.room_ids[0]}", headers=csrf(client))
        assert response.status_code == 409
        # 102 — без истории (только отозванный QR): удаляется вместе с токенами.
        response = await client.delete(f"{ROOMS}/{hotel.room_ids[1]}", headers=csrf(client))
        assert response.status_code == 204
        assert [r["number"] for r in (await client.get(ROOMS)).json()] == ["101"]


# ── QR ──────────────────────────────────────────────────────────


async def test_issue_rotates_and_revoke_kills_sessions(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    room_id = hotel.room_ids[0]
    async with logged_in(admin) as client:
        first = (await client.post(f"{ROOMS}/{room_id}/token", headers=csrf(client))).json()
        assert first["url"].endswith(f"/g/{first['token']}")
        second = (await client.post(f"{ROOMS}/{room_id}/token", headers=csrf(client))).json()
        # Ротация: работает только последний QR, включая старый из фикстуры.
        assert await _room_of(second["token"]) == hotel.room_ids[0]
        assert await _room_of(first["token"]) is None
        assert await _room_of(hotel.active_token) is None
        [(active,)] = await db_execute(
            migrator_engine, hotel.hotel_id,
            "SELECT count(*) FROM room_tokens WHERE room_id = :r AND revoked_at IS NULL",
            {"r": room_id},
        )
        assert active == 1

        response = await client.delete(f"{ROOMS}/{room_id}/token", headers=csrf(client))
        assert response.status_code == 204
    assert await _room_of(second["token"]) is None


async def test_revoking_qr_revokes_sessions_issued_by_it(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        response = await client.delete(f"{ROOMS}/{hotel.room_ids[0]}/token", headers=csrf(client))
        assert response.status_code == 204
    async with SessionFactory() as session:
        assert await resolve_guest_session(session, hash_opaque_token(hotel.active_session)) is None


# ── Печать табличек ─────────────────────────────────────────────


async def test_qr_plates_prints_rooms_without_qr(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        await client.post(f"{ROOMS}/bulk", json={"numbers": "201-203"}, headers=csrf(client))
        response = await client.post(f"{ROOMS}/qr-plates", json={}, headers=csrf(client))
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/pdf"
        assert "attachment" in response.headers["content-disposition"]
        assert response.headers["x-plates-count"] == "4"      # 102, 201, 202, 203
        assert response.headers["x-skipped-count"] == "1"     # у 101 QR уже есть

        pages, tokens = _pdf_tokens(response.content)
        assert pages == 1 and len(tokens) == 4
        rooms = {r["id"]: r["number"] for r in (await client.get(ROOMS)).json()}
        printed = {rooms[str(await _room_of(token))] for token in tokens}
        assert printed == {"102", "201", "202", "203"}
        assert await _room_of(hotel.active_token) == hotel.room_ids[0]   # 101 не тронут

        again = await client.post(f"{ROOMS}/qr-plates", json={}, headers=csrf(client))
        assert again.status_code == 409   # печатать нечего: у всех уже есть QR

    issued = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT count(*) FROM audit_log WHERE action = 'room_token.issued' AND actor_staff_id = :a",
        {"a": admin.id},
    )
    assert issued == [(4,)]


async def test_qr_plates_rotate_reprints_selected_rooms(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        response = await client.post(
            f"{ROOMS}/qr-plates",
            json={"room_ids": [str(hotel.room_ids[0])], "rotate": True},
            headers=csrf(client),
        )
        assert response.status_code == 200
        _, [token] = _pdf_tokens(response.content)
    assert await _room_of(token) == hotel.room_ids[0]
    assert await _room_of(hotel.active_token) is None       # старая табличка больше не работает


async def test_qr_plates_rejects_foreign_or_inactive_rooms(
    tenants: Tenants, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        for room_ids in ([str(tenants.b.room_ids[0])], [str(uuid4())]):
            response = await client.post(
                f"{ROOMS}/qr-plates", json={"room_ids": room_ids}, headers=csrf(client)
            )
            assert response.status_code == 404
    assert await _room_of(tenants.b.active_token) == tenants.b.room_ids[0]


# ── Окно повторной печати (24 ч) ────────────────────────────────


async def test_print_job_can_be_redownloaded_without_rotation(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    """Принтер зажевал листы: тот же PDF скачивается ещё раз, QR не перевыпускаются."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        await client.post(f"{ROOMS}/bulk", json={"numbers": "201-202"}, headers=csrf(client))
        printed = await client.post(f"{ROOMS}/qr-plates", json={}, headers=csrf(client))
        job_id = printed.headers["x-print-job-id"]
        assert printed.headers["x-print-job-expires-at"]
        _, original = _pdf_tokens(printed.content)
        assert len(original) == 3                              # 102, 201, 202

        jobs = (await client.get(f"{ROOMS}/qr-plates")).json()
        assert [(j["id"], j["plates"]) for j in jobs] == [(job_id, 3)]
        assert "token" not in str(jobs)

        again = await client.get(f"{ROOMS}/qr-plates/{job_id}/pdf")
        assert again.status_code == 200 and again.headers["x-excluded-count"] == "0"
        _, reprinted = _pdf_tokens(again.content)
        assert sorted(reprinted) == sorted(original)           # те же QR, без ротации
        for token in original:
            assert await _room_of(token) is not None

    events = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT entity_id::text, data->>'plates' FROM audit_log "
        "WHERE action = 'qr_plates.redownloaded'",
    )
    assert events == [(job_id, "3")]


async def test_redownload_skips_reissued_qr(make_hotel: MakeHotel, make_staff: MakeStaff) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin) as client:
        await client.post(f"{ROOMS}/bulk", json={"numbers": "201"}, headers=csrf(client))
        printed = await client.post(f"{ROOMS}/qr-plates", json={}, headers=csrf(client))
        job_id = printed.headers["x-print-job-id"]
        rooms = {r["number"]: r["id"] for r in (await client.get(ROOMS)).json()}

        # После печати QR номера 201 перевыпустили: его табличка из задания — мёртвая.
        await client.post(f"{ROOMS}/{rooms['201']}/token", headers=csrf(client))
        again = await client.get(f"{ROOMS}/qr-plates/{job_id}/pdf")
        assert again.headers["x-plates-count"] == "1"
        assert again.headers["x-excluded-count"] == "1"
        _, [token] = _pdf_tokens(again.content)
        assert str(await _room_of(token)) == rooms["102"]

        await client.delete(f"{ROOMS}/{rooms['102']}/token", headers=csrf(client))
        gone = await client.get(f"{ROOMS}/qr-plates/{job_id}/pdf")
        assert gone.status_code == 409


async def test_print_job_is_per_hotel_and_expires(
    make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    first, second = await make_hotel(), await make_hotel()
    admin_1 = await make_staff(first, role=StaffRole.HOTEL_ADMIN)
    admin_2 = await make_staff(second, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin_1) as client:
        printed = await client.post(f"{ROOMS}/qr-plates", json={}, headers=csrf(client))
        job_id = printed.headers["x-print-job-id"]
    async with logged_in(admin_2, ip="10.60.0.2") as other:
        assert (await other.get(f"{ROOMS}/qr-plates/{job_id}/pdf")).status_code == 404
        assert (await other.get(f"{ROOMS}/qr-plates")).json() == []

    await redis.delete(print_jobs.JOB_KEY.format(job_id=job_id))   # истекло 24 ч
    async with logged_in(admin_1) as client:
        response = await client.get(f"{ROOMS}/qr-plates/{job_id}/pdf")
        assert response.status_code == 404
        assert (await client.get(f"{ROOMS}/qr-plates")).json() == []

"""Seed: демо-отель полностью рабочий и проверяется глазами API (роль hotelos_app)."""

from collections import Counter

import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli.seed import DEMO_SLUG, DemoSeedResult, run
from app.core.security import hash_opaque_token, verify_password
from app.core.tenancy import TenantContext
from app.db.models import (
    AuditLog,
    Hotel,
    HotelService,
    Request,
    RequestEvent,
    Room,
    RoomToken,
    ServiceType,
    StaffUser,
)
from app.db.resolvers import resolve_hotel_by_slug, resolve_room_token
from app.db.session import SessionFactory, tenant_session
from app.modules.catalog.defaults import MVP_SERVICE_TYPES
from app.modules.requests.models import CLOSED_STATUSES, RequestEventType
from app.modules.staff.models import StaffRole


@pytest.fixture(scope="module")
async def seeded(migrator_engine: AsyncEngine) -> DemoSeedResult:
    result = await run(migrator_engine, reset=True)
    assert result is not None
    return result


def test_catalog_schemas_are_valid_json_schema() -> None:
    assert [s["code"] for s in MVP_SERVICE_TYPES] == [
        "taxi", "transfer", "housekeeping", "reception", "maintenance"
    ]
    for item in MVP_SERVICE_TYPES:
        Draft202012Validator.check_schema(item["form_schema"])
        assert set(item["title"]) == {"en", "ru", "uz"}


async def test_demo_hotel_contents(seeded: DemoSeedResult) -> None:
    async with tenant_session(TenantContext(seeded.hotel_id)) as s:
        async def count(model) -> int:
            return (await s.execute(select(func.count()).select_from(model))).scalar_one()

        hotel = (await s.execute(select(Hotel))).scalar_one()
        assert hotel.slug == DEMO_SLUG
        assert await count(Room) == 10
        active_tokens = (
            await s.execute(select(func.count()).where(RoomToken.revoked_at.is_(None)))
        ).scalar_one()
        assert active_tokens == 10
        assert await count(HotelService) == 5

        staff = (await s.execute(select(StaffUser))).scalars().all()
        assert sorted(u.role for u in staff) == sorted([StaffRole.HOTEL_ADMIN, StaffRole.RECEPTION])
        for user in staff:
            assert user.password_hash.startswith("$argon2id$")
            assert verify_password(user.password_hash, seeded.staff_password)

        requests = (await s.execute(select(Request).order_by(Request.number))).scalars().all()
        assert [r.number for r in requests] == [1, 2, 3, 4, 5, 6]
        assert hotel.last_request_number == 6
        assert len({r.status for r in requests}) == 5, "в демо должны быть все статусы"
        for r in requests:
            assert (r.status in CLOSED_STATUSES) == (r.closed_at is not None)

        schema_rows = await s.execute(select(ServiceType.id, ServiceType.form_schema))
        schemas = dict(schema_rows.tuples().all())
        for r in requests:
            Draft202012Validator(schemas[r.service_type_id]).validate(r.payload)

        events = (await s.execute(select(RequestEvent))).scalars().all()
        created = Counter(e.request_id for e in events if e.event_type == RequestEventType.CREATED)
        assert set(created) == {r.id for r in requests} and set(created.values()) == {1}
        # История согласована со статусом: цепочка new → ... из status_changed
        # заканчивается ровно текущим статусом заявки.
        for r in requests:
            transitions = {
                e.from_status: e.to_status
                for e in events
                if e.request_id == r.id and e.event_type == RequestEventType.STATUS_CHANGED
            }
            status = "new"
            while status in transitions:
                status = transitions.pop(status)
            assert status == r.status and not transitions
        assert await count(AuditLog) == 1


async def test_qr_tokens_resolve_to_their_rooms(seeded: DemoSeedResult) -> None:
    async with tenant_session(TenantContext(seeded.hotel_id)) as s:
        room_by_id = dict((await s.execute(select(Room.id, Room.number))).tuples().all())
    async with SessionFactory() as session:
        for number, token in seeded.room_tokens.items():
            match = await resolve_room_token(session, hash_opaque_token(token))
            assert match is not None
            assert match.hotel_id == seeded.hotel_id
            assert room_by_id[match.room_id] == number


async def test_seed_is_idempotent(migrator_engine: AsyncEngine, seeded: DemoSeedResult) -> None:
    assert await run(migrator_engine) is None   # уже есть → ничего не делает
    async with SessionFactory() as session:
        assert await resolve_hotel_by_slug(session, DEMO_SLUG) == seeded.hotel_id
    async with tenant_session(TenantContext(seeded.hotel_id)) as s:
        assert (await s.execute(select(func.count()).select_from(Request))).scalar_one() == 6

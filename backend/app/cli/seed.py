"""Seed: справочник услуг + демо-отель. Выполняется ролью hotelos_migrator.

    python -m app.cli.seed                 # справочник + демо-отель (идемпотентно)
    python -m app.cli.seed --reset         # пересоздать демо-отель (новые QR-токены)
    python -m app.cli.seed --catalog-only  # только справочник услуг (годится для prod)

Справочник service_types — upsert по code, безопасен в любом окружении.
Демо-отель — только не в production. Повторный запуск без --reset ничего не
меняет: QR-токены хранятся только хешами, показать их второй раз невозможно.

Мигратор — владелец таблиц, но RLS на него действует (FORCE), поэтому данные
отеля пишутся через tenant_session с контекстом этого отеля — тем же путём,
что и в API. Это заодно проверка, что политики WITH CHECK пропускают свои строки.
"""

import argparse
import asyncio
import secrets
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from jsonschema import Draft202012Validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings, settings
from app.core.ids import uuid7
from app.core.security import generate_opaque_token, hash_opaque_token, hash_password
from app.core.tenancy import TenantContext
from app.db.resolvers import resolve_hotel_by_slug
from app.db.session import SharedDatabaseRouter, tenant_session
from app.modules.audit.models import AuditLog
from app.modules.catalog.defaults import MVP_SERVICE_TYPES
from app.modules.catalog.models import HotelService, ServiceType
from app.modules.guests.models import GUEST_SESSION_TTL_HOURS, GuestSession
from app.modules.hotels.models import Hotel
from app.modules.requests.models import (
    CLOSED_STATUSES,
    ActorType,
    Request,
    RequestEvent,
    RequestEventType,
    RequestStatus,
)
from app.modules.requests.service import allocate_request_number
from app.modules.rooms.models import Room, RoomToken
from app.modules.staff.models import StaffRole, StaffUser

DEMO_SLUG = "demo"
DEMO_ROOMS = [(f"{floor}{n:02d}", floor) for floor in (1, 2) for n in range(1, 6)]
DEMO_STAFF = [
    ("admin@demo.hotelos.uz", "Dilnoza Karimova", StaffRole.HOTEL_ADMIN),
    ("reception@demo.hotelos.uz", "Aziz Rahimov", StaffRole.RECEPTION),
]

# Путь статусов для демо-заявок: new → accepted → in_progress → done.
_FORWARD = [
    RequestStatus.NEW,
    RequestStatus.ACCEPTED,
    RequestStatus.IN_PROGRESS,
    RequestStatus.DONE,
]


@dataclass
class DemoSeedResult:
    hotel_id: UUID
    staff_password: str
    room_tokens: dict[str, str] = field(default_factory=dict)   # номер → токен из QR
    request_numbers: list[int] = field(default_factory=list)


def _status_path(target: RequestStatus) -> list[RequestStatus]:
    if target is RequestStatus.CANCELLED:
        return [RequestStatus.NEW, RequestStatus.CANCELLED]
    return _FORWARD[: _FORWARD.index(target) + 1]


def _demo_requests(now: datetime) -> list[dict[str, Any]]:
    tomorrow_0630 = (now + timedelta(days=1)).replace(hour=1, minute=30, second=0, microsecond=0)
    return [
        {
            "room": "101", "service": "taxi", "status": RequestStatus.DONE, "locale": "ru",
            "payload": {"destination": "Chorsu Bazaar", "passengers": 2},
        },
        {
            "room": "101", "service": "housekeeping", "status": RequestStatus.IN_PROGRESS,
            "locale": "ru", "payload": {"tasks": ["towels", "water"], "when": "now"},
        },
        {
            "room": "203", "service": "transfer", "status": RequestStatus.ACCEPTED,
            "locale": "en",
            "payload": {
                "direction": "to_airport",
                "datetime": tomorrow_0630.isoformat(),   # 06:30 по Ташкенту (UTC+5)
                "flight_number": "HY 601",
                "passengers": 1,
                "luggage": 2,
            },
        },
        {
            "room": "203", "service": "maintenance", "status": RequestStatus.NEW, "locale": "ru",
            "payload": {
                "category": "air_conditioning",
                "description": "Кондиционер не охлаждает",
                "urgent": True,
            },
        },
        {
            "room": "204", "service": "reception", "status": RequestStatus.NEW, "locale": "uz",
            "payload": {"topic": "late_checkout", "message": "Soat 14:00 da chiqsam bo'ladimi?"},
        },
        {
            "room": "204", "service": "taxi", "status": RequestStatus.CANCELLED, "locale": "en",
            "payload": {"destination": "Tashkent City Mall", "passengers": 1},
        },
    ]


# ── Справочник ──────────────────────────────────────────────────


async def sync_service_catalog(session: AsyncSession) -> dict[str, UUID]:
    """Upsert справочника по code. is_active не трогаем: его мог выключить админ."""
    for item in MVP_SERVICE_TYPES:
        Draft202012Validator.check_schema(item["form_schema"])
        stmt = pg_insert(ServiceType).values(id=uuid7(), is_active=True, **item)
        stmt = stmt.on_conflict_do_update(
            index_elements=[ServiceType.code],
            set_={
                "title": stmt.excluded.title,
                "description": stmt.excluded.description,
                "icon": stmt.excluded.icon,
                "form_schema": stmt.excluded.form_schema,
                "sort_order": stmt.excluded.sort_order,
                "updated_at": func.now(),
            },
        )
        await session.execute(stmt)
    rows = await session.execute(select(ServiceType.code, ServiceType.id))
    return dict(rows.tuples().all())


# ── Демо-отель ──────────────────────────────────────────────────


async def _delete_hotel(router: SharedDatabaseRouter, hotel_id: UUID) -> None:
    # hotel_id → hotels ON DELETE CASCADE; каскадные удаления идут внутри RI-триггеров
    # и не зависят от RLS. Сам DELETE hotels проходит политику благодаря контексту.
    async with tenant_session(TenantContext(hotel_id), router) as session:
        await session.execute(delete(Hotel).where(Hotel.id == hotel_id))


async def seed_demo(
    engine: AsyncEngine, catalog: dict[str, UUID], *, staff_password: str
) -> DemoSeedResult:
    router = SharedDatabaseRouter(engine)
    hotel_id = uuid7()
    tenant = TenantContext(hotel_id)
    result = DemoSeedResult(hotel_id=hotel_id, staff_password=staff_password)
    now = datetime.now(UTC)
    schemas = {
        item["code"]: Draft202012Validator(item["form_schema"]) for item in MVP_SERVICE_TYPES
    }

    async with tenant_session(tenant, router) as session:
        session.add(
            Hotel(
                id=hotel_id,
                slug=DEMO_SLUG,
                name="HotelOS Demo Hotel",
                timezone="Asia/Tashkent",
                default_locale="ru",
                settings={"reception_phone": "+998 71 200 00 00", "wifi_name": "Demo-Guest"},
            )
        )
        await session.flush()

        staff = [
            StaffUser(
                hotel_id=hotel_id,
                email=email,
                full_name=name,
                role=role,
                password_hash=hash_password(staff_password),
            )
            for email, name, role in DEMO_STAFF
        ]
        rooms = {
            number: Room(hotel_id=hotel_id, number=number, floor=floor)
            for number, floor in DEMO_ROOMS
        }
        session.add_all([*staff, *rooms.values()])
        session.add_all(
            HotelService(hotel_id=hotel_id, service_type_id=catalog[item["code"]],
                         sort_order=item["sort_order"])
            for item in MVP_SERVICE_TYPES
        )
        await session.flush()
        reception = next(s for s in staff if s.role is StaffRole.RECEPTION)

        tokens: dict[str, RoomToken] = {}
        for number, room in rooms.items():
            plain = generate_opaque_token()
            result.room_tokens[number] = plain
            tokens[number] = RoomToken(
                hotel_id=hotel_id, room_id=room.id, token_hash=hash_opaque_token(plain)
            )
        session.add_all(tokens.values())
        await session.flush()

        guest_sessions = {
            number: GuestSession(
                hotel_id=hotel_id,
                room_id=rooms[number].id,
                room_token_id=tokens[number].id,
                session_hash=hash_opaque_token(generate_opaque_token()),
                locale=locale,
                expires_at=now + timedelta(hours=GUEST_SESSION_TTL_HOURS),
            )
            for number, locale in (("101", "ru"), ("203", "en"), ("204", "uz"))
        }
        session.add_all(guest_sessions.values())
        await session.flush()

        for spec in _demo_requests(now):
            schemas[spec["service"]].validate(spec["payload"])
            status: RequestStatus = spec["status"]
            number = await allocate_request_number(session, hotel_id)
            request = Request(
                hotel_id=hotel_id,
                number=number,
                room_id=rooms[spec["room"]].id,
                guest_session_id=guest_sessions[spec["room"]].id,
                service_type_id=catalog[spec["service"]],
                status=status,
                payload=spec["payload"],
                locale=spec["locale"],
                assigned_staff_id=reception.id if status is not RequestStatus.NEW else None,
                closed_at=now if status in CLOSED_STATUSES else None,
            )
            session.add(request)
            await session.flush()
            result.request_numbers.append(number)

            path = _status_path(status)
            session.add(
                RequestEvent(
                    hotel_id=hotel_id,
                    request_id=request.id,
                    event_type=RequestEventType.CREATED,
                    to_status=RequestStatus.NEW,
                    actor_type=ActorType.GUEST,
                )
            )
            for prev, nxt in zip(path, path[1:], strict=False):
                by_guest = nxt is RequestStatus.CANCELLED
                session.add(
                    RequestEvent(
                        hotel_id=hotel_id,
                        request_id=request.id,
                        event_type=RequestEventType.STATUS_CHANGED,
                        from_status=prev,
                        to_status=nxt,
                        actor_type=ActorType.GUEST if by_guest else ActorType.STAFF,
                        actor_staff_id=None if by_guest else reception.id,
                    )
                )

        session.add(
            AuditLog(
                hotel_id=hotel_id,
                actor_type=ActorType.SYSTEM,
                action="demo.seeded",
                entity_type="hotel",
                entity_id=hotel_id,
                data={"rooms": len(rooms), "requests": len(result.request_numbers)},
            )
        )

    return result


# ── Оркестрация ─────────────────────────────────────────────────


async def run(
    engine: AsyncEngine,
    *,
    reset: bool = False,
    catalog_only: bool = False,
    cfg: Settings = settings,
) -> DemoSeedResult | None:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        catalog = await sync_service_catalog(session)
        await session.commit()
        print(f"  ✓ service_types: {', '.join(sorted(catalog))}")

        if catalog_only:
            return None
        if cfg.environment == "production":
            raise RuntimeError("демо-данные в production не создаются (используйте --catalog-only)")

        existing = await resolve_hotel_by_slug(session, DEMO_SLUG)
        await session.commit()

    if existing is not None:
        if not reset:
            print(f"  • demo hotel already exists ({existing}); --reset to recreate")
            return None
        await _delete_hotel(SharedDatabaseRouter(engine), existing)
        print(f"  ✓ demo hotel {existing} deleted")

    password = (
        cfg.seed_staff_password.get_secret_value()
        if cfg.seed_staff_password
        else secrets.token_urlsafe(12)
    )
    result = await seed_demo(engine, catalog, staff_password=password)
    _print_summary(result, cfg)
    return result


def _print_summary(result: DemoSeedResult, cfg: Settings) -> None:
    base = cfg.guest_app_url.rstrip("/")
    print(f"  ✓ demo hotel '{DEMO_SLUG}': {result.hotel_id}")
    print(f"  ✓ requests: #{', #'.join(map(str, result.request_numbers))}")
    print("\n  Staff (пароль один на обоих):")
    for email, _, role in DEMO_STAFF:
        print(f"    {role.value:<12} {email}")
    print(f"    password     {result.staff_password}")
    print("\n  QR-ссылки номеров (показываются один раз — в БД только sha256):")
    for number, token in result.room_tokens.items():
        print(f"    {number}  {base}/g/{token}")
    print()


async def _main(args: argparse.Namespace) -> int:
    engine = create_async_engine(settings.migrator_url("asyncpg"), poolclass=NullPool)
    try:
        await run(engine, reset=args.reset, catalog_only=args.catalog_only)
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HotelOS seed")
    parser.add_argument("--reset", action="store_true", help="пересоздать демо-отель")
    parser.add_argument("--catalog-only", action="store_true", help="только справочник услуг")
    return asyncio.run(_main(parser.parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())

"""Тесты работают с отдельной БД того же кластера (TEST_POSTGRES_DB, по умолчанию hotelos_test).

На каждую сессию: bootstrap ролей → DROP/CREATE БД → alembic upgrade head (hotelos_migrator).
Тенант-данные создаются мигратором через tenant_session (как seed), а проверки
изоляции выполняются ролью hotelos_app — той же, что и у API.
"""

import os

TEST_DB = os.environ.get("TEST_POSTGRES_DB", "hotelos_test")
if not TEST_DB.endswith("_test"):
    raise RuntimeError(f"TEST_POSTGRES_DB={TEST_DB!r}: имя тестовой БД — только *_test")
# До импорта app: Settings кешируются при первом импорте.
os.environ["POSTGRES_DB"] = TEST_DB

from collections.abc import AsyncIterator  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402
from dataclasses import dataclass, field  # noqa: E402
from datetime import UTC, datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from uuid import UUID  # noqa: E402

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import DBAPIError  # noqa: E402
from sqlalchemy.ext.asyncio import (  # noqa: E402
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    create_async_engine,
)
from sqlalchemy.pool import NullPool  # noqa: E402

from app.cli.db_bootstrap import bootstrap  # noqa: E402
from app.cli.seed import sync_service_catalog  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.ids import uuid7  # noqa: E402
from app.core.security import generate_opaque_token, hash_opaque_token, hash_password  # noqa: E402
from app.core.tenancy import TenantContext  # noqa: E402
from app.db import session as db_session  # noqa: E402
from app.db.models import (  # noqa: E402
    AuditLog,
    GuestSession,
    Hotel,
    HotelService,
    Request,
    RequestEvent,
    Room,
    RoomToken,
    StaffUser,
    TelegramChat,
)
from app.db.session import SharedDatabaseRouter, tenant_session  # noqa: E402
from app.modules.requests.models import ActorType, RequestEventType  # noqa: E402
from app.modules.staff.models import StaffRole  # noqa: E402

BACKEND_DIR = Path(__file__).resolve().parents[1]

# Таблица → колонка тенанта. Должна совпадать с миграцией 0002 и с pg_catalog —
# это проверяет test_rls_covers_every_tenant_table.
TENANT_TABLES: dict[str, str] = {
    "hotels": "id",
    "staff_users": "hotel_id",
    "rooms": "hotel_id",
    "room_tokens": "hotel_id",
    "guest_sessions": "hotel_id",
    "hotel_services": "hotel_id",
    "requests": "hotel_id",
    "request_events": "hotel_id",
    "telegram_chats": "hotel_id",
    "audit_log": "hotel_id",
}


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    # Все async-тесты — в одном session-scoped event loop (см. pyproject).
    marker = pytest.mark.asyncio(loop_scope="session")
    for item in items:
        if pytest_asyncio.is_async_test(item):
            item.add_marker(marker, append=False)


def alembic_config(database: str = TEST_DB) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.attributes["sqlalchemy_url"] = settings.migrator_url("psycopg2", database)
    cfg.attributes["configure_logger"] = False
    return cfg


def sqlstate(exc: DBAPIError) -> str | None:
    """SQLSTATE из исключения asyncpg/psycopg2, обёрнутого SQLAlchemy."""
    orig = exc.orig
    return getattr(orig, "sqlstate", None) or getattr(orig.__cause__, "sqlstate", None)


# ── БД и движки ─────────────────────────────────────────────────


@pytest.fixture(scope="session", autouse=True)
def database() -> str:
    bootstrap(TEST_DB, recreate=True)
    command.upgrade(alembic_config(), "head")
    return TEST_DB


@pytest_asyncio.fixture(scope="session")
async def app_engine(database: str) -> AsyncIterator[AsyncEngine]:
    """Глобальный engine приложения (роль hotelos_app) — проверяем реальную проводку."""
    yield db_session.engine
    await db_session.engine.dispose()


@pytest_asyncio.fixture(scope="session")
async def migrator_engine(database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.migrator_url("asyncpg"), poolclass=NullPool)
    yield engine
    await engine.dispose()


@asynccontextmanager
async def as_tenant(
    engine: AsyncEngine, hotel_id: UUID | None
) -> AsyncIterator[AsyncConnection]:
    """Сырое соединение в транзакции с app.hotel_id (или без). Всегда откатывается."""
    async with engine.connect() as conn:
        tx = await conn.begin()
        try:
            if hotel_id is not None:
                await conn.execute(
                    text("SELECT set_config('app.hotel_id', :h, true)"), {"h": str(hotel_id)}
                )
            yield conn
        finally:
            if tx.is_active:
                await tx.rollback()


# ── Тенант-данные ───────────────────────────────────────────────


@dataclass
class TenantData:
    hotel_id: UUID
    slug: str
    chat_id: int
    room_ids: list[UUID] = field(default_factory=list)
    staff_id: UUID | None = None
    request_id: UUID | None = None
    active_token: str = ""
    revoked_token: str = ""
    active_session: str = ""
    expired_session: str = ""
    revoked_session: str = ""


@dataclass
class Tenants:
    a: TenantData
    b: TenantData
    c_inactive: TenantData


async def _create_tenant(
    engine: AsyncEngine, catalog: dict[str, UUID], slug: str, chat_id: int, *, is_active: bool
) -> TenantData:
    """Отель с минимум одной строкой в КАЖДОЙ тенант-таблице."""
    now = datetime.now(UTC)
    # id задаём сами: контекст тенанта нужен ДО INSERT (WITH CHECK на hotels).
    hotel = Hotel(id=uuid7(), slug=slug, name=f"Hotel {slug}", is_active=is_active)
    data = TenantData(hotel_id=hotel.id, slug=slug, chat_id=chat_id)
    tokens = {name: generate_opaque_token() for name in (
        "active_token", "revoked_token", "active_session", "expired_session", "revoked_session"
    )}
    for name, value in tokens.items():
        setattr(data, name, value)

    router = SharedDatabaseRouter(engine)
    async with tenant_session(TenantContext(hotel.id), router) as s:
        s.add(hotel)
        await s.flush()
        staff = StaffUser(
            hotel_id=hotel.id,
            email=f"admin@{slug}.test",
            full_name="Admin",
            role=StaffRole.HOTEL_ADMIN,
            password_hash=hash_password("x"),
        )
        rooms = [Room(hotel_id=hotel.id, number=n, floor=1) for n in ("101", "102")]
        s.add_all([staff, *rooms])
        s.add(HotelService(hotel_id=hotel.id, service_type_id=catalog["taxi"]))
        s.add(TelegramChat(hotel_id=hotel.id, chat_id=chat_id, title=f"{slug} reception"))
        await s.flush()

        active = RoomToken(
            hotel_id=hotel.id, room_id=rooms[0].id,
            token_hash=hash_opaque_token(tokens["active_token"]),
        )
        revoked = RoomToken(
            hotel_id=hotel.id, room_id=rooms[1].id,
            token_hash=hash_opaque_token(tokens["revoked_token"]), revoked_at=now,
        )
        s.add_all([active, revoked])
        await s.flush()

        def _session(token: str, **kw) -> GuestSession:
            return GuestSession(
                hotel_id=hotel.id, room_id=rooms[0].id, room_token_id=active.id,
                session_hash=hash_opaque_token(token), locale="ru", **kw,
            )

        live = _session(tokens["active_session"], expires_at=now + timedelta(hours=24))
        s.add_all([
            live,
            _session(
                tokens["expired_session"],
                created_at=now - timedelta(days=2), expires_at=now - timedelta(days=1),
            ),
            _session(
                tokens["revoked_session"], expires_at=now + timedelta(hours=24), revoked_at=now
            ),
        ])
        await s.flush()

        request = Request(
            hotel_id=hotel.id, number=1, room_id=rooms[0].id, guest_session_id=live.id,
            service_type_id=catalog["taxi"], payload={"destination": "Airport"}, locale="ru",
        )
        s.add(request)
        await s.flush()
        s.add(RequestEvent(
            hotel_id=hotel.id, request_id=request.id, event_type=RequestEventType.CREATED,
            to_status="new", actor_type=ActorType.GUEST,
        ))
        s.add(AuditLog(
            hotel_id=hotel.id, actor_type=ActorType.STAFF, actor_staff_id=staff.id,
            action="test.created", entity_type="hotel", entity_id=hotel.id,
        ))
        await s.flush()

        data.room_ids = [r.id for r in rooms]
        data.staff_id = staff.id
        data.request_id = request.id
    return data


@pytest_asyncio.fixture(scope="session")
async def catalog(migrator_engine: AsyncEngine) -> dict[str, UUID]:
    async with AsyncSession(migrator_engine) as s:
        result = await sync_service_catalog(s)
        await s.commit()
    return result


@pytest_asyncio.fixture(scope="session")
async def tenants(migrator_engine: AsyncEngine, catalog: dict[str, UUID]) -> Tenants:
    return Tenants(
        a=await _create_tenant(migrator_engine, catalog, "alpha", -1001, is_active=True),
        b=await _create_tenant(migrator_engine, catalog, "bravo", -1002, is_active=True),
        c_inactive=await _create_tenant(
            migrator_engine, catalog, "charlie", -1003, is_active=False
        ),
    )

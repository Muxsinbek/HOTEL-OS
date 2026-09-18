"""Изоляция тенантов на уровне БД (роль hotelos_app, та же, что у API).

Главное свойство: пользователь отеля A не получает НИ ОДНОЙ строки отеля B ни из одной
тенант-таблицы — в том числе когда в запросе «забыт» WHERE hotel_id, когда hotel_id B
указан явно, и когда контекст тенанта не установлен вовсе.
"""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import settings
from app.core.tenancy import TenantContext
from app.db.models import TENANT_MODELS
from app.db.session import SharedDatabaseRouter, tenant_session
from tests.conftest import TENANT_TABLES, Tenants, as_tenant, sqlstate

INSUFFICIENT_PRIVILEGE = "42501"   # и «permission denied», и «violates row-level security»
FOREIGN_KEY_VIOLATION = "23503"

# Безобидная колонка для UPDATE-проб (на hotels приложению разрешены не все колонки).
TOUCH_COLUMN = {
    "hotels": "name",
    "staff_users": "full_name",
    "rooms": "number",
    "room_tokens": "revoked_at",
    "guest_sessions": "revoked_at",
    "hotel_services": "sort_order",
    "requests": "locale",
    "telegram_chats": "title",
}
APPEND_ONLY = {"request_events", "audit_log"}
NO_DELETE = {"hotels", *APPEND_ONLY}

ALL_TABLES = pytest.mark.parametrize("table", list(TENANT_TABLES))


# ── Схема: RLS действительно везде ──────────────────────────────


async def test_rls_covers_every_tenant_table(app_engine: AsyncEngine) -> None:
    async with as_tenant(app_engine, None) as conn:
        with_hotel_id = set(
            (
                await conn.execute(text("""
                    SELECT table_name FROM information_schema.columns
                    WHERE table_schema = 'public' AND column_name = 'hotel_id'
                """))
            ).scalars()
        )
        protected = set(
            (
                await conn.execute(text("""
                    SELECT c.relname FROM pg_class c
                    JOIN pg_policy p ON p.polrelid = c.oid AND p.polname = 'tenant_isolation'
                    WHERE c.relnamespace = 'public'::regnamespace
                      AND c.relrowsecurity AND c.relforcerowsecurity
                """))
            ).scalars()
        )

    expected = set(TENANT_TABLES)
    # Любая новая таблица с hotel_id без RLS уронит этот тест.
    assert with_hotel_id | {"hotels"} == expected
    assert protected == expected
    assert {m.__tablename__ for m in TENANT_MODELS} == expected


async def test_app_role_cannot_bypass_rls(app_engine: AsyncEngine) -> None:
    async with as_tenant(app_engine, None) as conn:
        role = (
            await conn.execute(text("""
                SELECT current_user AS name, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb
                FROM pg_roles WHERE rolname = current_user
            """))
        ).one()
        owned = (
            await conn.execute(text("""
                SELECT count(*) FROM pg_class
                WHERE relnamespace = 'public'::regnamespace AND relowner = current_user::regrole
            """))
        ).scalar_one()
        membership = (
            await conn.execute(text("""
                SELECT pg_has_role(current_user, 'hotelos_migrator', 'MEMBER'),
                       pg_has_role(current_user, 'hotelos_resolver', 'MEMBER'),
                       has_schema_privilege('public', 'CREATE')
            """))
        ).one()

    assert role.name == "hotelos_app"
    assert not (role.rolsuper or role.rolbypassrls or role.rolcreaterole or role.rolcreatedb)
    assert owned == 0, "владелец таблицы обходит RLS без FORCE — app не должен ничем владеть"
    assert tuple(membership) == (False, False, False)


# ── Чтение ──────────────────────────────────────────────────────


@ALL_TABLES
async def test_forgotten_where_returns_only_own_rows(
    app_engine: AsyncEngine, tenants: Tenants, table: str
) -> None:
    """SELECT без WHERE hotel_id: видны строго строки своего отеля."""
    column = TENANT_TABLES[table]
    for me in (tenants.a, tenants.b):
        async with as_tenant(app_engine, me.hotel_id) as conn:
            owners = (await conn.execute(text(f"SELECT {column} FROM {table}"))).scalars().all()
        assert owners, f"{table}: нет данных — тест был бы пустым"
        assert set(owners) == {me.hotel_id}


@ALL_TABLES
async def test_explicit_filter_by_other_hotel_returns_nothing(
    app_engine: AsyncEngine, tenants: Tenants, table: str
) -> None:
    column = TENANT_TABLES[table]
    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        count = (
            await conn.execute(
                text(f"SELECT count(*) FROM {table} WHERE {column} = :other"),
                {"other": tenants.b.hotel_id},
            )
        ).scalar_one()
    assert count == 0


@ALL_TABLES
async def test_no_tenant_context_sees_nothing(
    app_engine: AsyncEngine, tenants: Tenants, table: str
) -> None:
    """Контекст не установлен (забыли get_session/tenant_session) → пусто, не «всё»."""
    async with as_tenant(app_engine, None) as conn:
        count = (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
    assert count == 0


async def test_unknown_tenant_sees_nothing(app_engine: AsyncEngine, tenants: Tenants) -> None:
    async with as_tenant(app_engine, uuid4()) as conn:
        for table in TENANT_TABLES:
            assert (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one() == 0


async def test_malformed_tenant_value_fails_closed(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        await conn.execute(text("SELECT set_config('app.hotel_id', 'not-a-uuid', true)"))
        with pytest.raises(DBAPIError):
            await conn.execute(text("SELECT count(*) FROM rooms"))


# ── Запись ──────────────────────────────────────────────────────


@ALL_TABLES
async def test_cannot_update_other_hotel_rows(
    app_engine: AsyncEngine, tenants: Tenants, table: str
) -> None:
    column = TENANT_TABLES[table]
    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        if table in APPEND_ONLY:
            with pytest.raises(DBAPIError) as exc:
                await conn.execute(text(f"UPDATE {table} SET data = data"))
            assert sqlstate(exc.value) == INSUFFICIENT_PRIVILEGE
            return
        touch = TOUCH_COLUMN[table]
        result = await conn.execute(
            text(f"UPDATE {table} SET {touch} = {touch} WHERE {column} = :other"),
            {"other": tenants.b.hotel_id},
        )
        assert result.rowcount == 0
        # «Забытый» WHERE: обновляются только свои строки.
        result = await conn.execute(text(f"UPDATE {table} SET {touch} = {touch}"))
        own = (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        assert result.rowcount == own


@ALL_TABLES
async def test_cannot_delete_other_hotel_rows(
    app_engine: AsyncEngine, tenants: Tenants, table: str
) -> None:
    column = TENANT_TABLES[table]
    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        if table in NO_DELETE:
            with pytest.raises(DBAPIError) as exc:
                await conn.execute(text(f"DELETE FROM {table} WHERE {column} = :other"),
                                   {"other": tenants.b.hotel_id})
            assert sqlstate(exc.value) == INSUFFICIENT_PRIVILEGE
            return
        result = await conn.execute(
            text(f"DELETE FROM {table} WHERE {column} = :other"), {"other": tenants.b.hotel_id}
        )
        assert result.rowcount == 0


@ALL_TABLES
async def test_cannot_move_own_row_to_other_hotel(
    app_engine: AsyncEngine, tenants: Tenants, table: str
) -> None:
    """UPDATE hotel_id → чужой отель отбивается (WITH CHECK или отсутствие права)."""
    column = TENANT_TABLES[table]
    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(
                text(f"UPDATE {table} SET {column} = :other"), {"other": tenants.b.hotel_id}
            )
    assert sqlstate(exc.value) == INSUFFICIENT_PRIVILEGE


async def test_cannot_insert_row_for_other_hotel(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(
                text("INSERT INTO rooms (id, hotel_id, number) VALUES (:id, :h, '999')"),
                {"id": uuid4(), "h": tenants.b.hotel_id},
            )
        assert sqlstate(exc.value) == INSUFFICIENT_PRIVILEGE
        assert "row-level security" in str(exc.value)

    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(
                text("INSERT INTO audit_log (id, hotel_id, actor_type, action) "
                     "VALUES (:id, :h, 'system', 'forged')"),
                {"id": uuid4(), "h": tenants.b.hotel_id},
            )
        assert sqlstate(exc.value) == INSUFFICIENT_PRIVILEGE


async def test_cannot_reference_other_hotel_room(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    """Составной FK: своя заявка со ссылкой на номер чужого отеля невозможна."""
    async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
        service_type_id = (
            await conn.execute(text("SELECT id FROM service_types WHERE code = 'taxi'"))
        ).scalar_one()
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(
                text("""
                    INSERT INTO requests (id, hotel_id, number, room_id, service_type_id, locale)
                    VALUES (:id, :h, 999, :foreign_room, :st, 'ru')
                """),
                {
                    "id": uuid4(),
                    "h": tenants.a.hotel_id,
                    "foreign_room": tenants.b.room_ids[0],
                    "st": service_type_id,
                },
            )
    assert sqlstate(exc.value) == FOREIGN_KEY_VIOLATION


async def test_app_cannot_change_hotel_status_or_slug(
    app_engine: AsyncEngine, tenants: Tenants
) -> None:
    for column in ("is_active", "slug"):
        async with as_tenant(app_engine, tenants.a.hotel_id) as conn:
            with pytest.raises(DBAPIError) as exc:
                await conn.execute(text(f"UPDATE hotels SET {column} = {column}"))
        assert sqlstate(exc.value) == INSUFFICIENT_PRIVILEGE


# ── Пул соединений: SET LOCAL не утекает ────────────────────────


async def test_tenant_setting_does_not_leak_through_pool(tenants: Tenants) -> None:
    """Один физический коннект на двоих: после tenant_session(A) соединение
    возвращается в пул без тенанта (SET LOCAL, а не SET)."""
    engine = create_async_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        ctx = TenantContext(tenants.a.hotel_id)
        async with tenant_session(ctx, SharedDatabaseRouter(engine)) as session:
            pid_a = (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            assert (await session.execute(text("SELECT count(*) FROM rooms"))).scalar_one() > 0

        async with engine.connect() as conn:
            pid, setting, rooms = (
                await conn.execute(text(
                    "SELECT pg_backend_pid(), current_setting('app.hotel_id', true), "
                    "(SELECT count(*) FROM rooms)"
                ))
            ).one()
        assert pid == pid_a, "тест должен переиспользовать то же соединение"
        assert setting in (None, "")
        assert rooms == 0
    finally:
        await engine.dispose()

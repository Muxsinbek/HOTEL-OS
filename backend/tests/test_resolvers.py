"""SECURITY DEFINER резолверы: единственная легальная дыра в RLS — и она узкая."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.security import generate_opaque_token, hash_opaque_token
from app.db.resolvers import (
    resolve_guest_session,
    resolve_hotel_by_slug,
    resolve_room_token,
    resolve_telegram_chat,
)
from app.db.session import SessionFactory
from tests.conftest import Tenants, as_tenant, sqlstate


async def test_room_token_resolves_to_its_hotel_and_room(tenants: Tenants) -> None:
    async with SessionFactory() as session:
        for t in (tenants.a, tenants.b):
            match = await resolve_room_token(session, hash_opaque_token(t.active_token))
            assert match is not None
            assert (match.hotel_id, match.room_id) == (t.hotel_id, t.room_ids[0])


@pytest.mark.parametrize(
    "token", ["unknown", "revoked", "inactive_hotel"], ids=str
)
async def test_room_token_rejects(tenants: Tenants, token: str) -> None:
    value = {
        "unknown": generate_opaque_token(),
        "revoked": tenants.a.revoked_token,
        "inactive_hotel": tenants.c_inactive.active_token,
    }[token]
    async with SessionFactory() as session:
        assert await resolve_room_token(session, hash_opaque_token(value)) is None


async def test_guest_session_resolution(tenants: Tenants) -> None:
    async with SessionFactory() as session:
        match = await resolve_guest_session(session, hash_opaque_token(tenants.a.active_session))
        assert match is not None and match.hotel_id == tenants.a.hotel_id
        for dead in (
            tenants.a.expired_session,
            tenants.a.revoked_session,
            tenants.c_inactive.active_session,
            generate_opaque_token(),
        ):
            assert await resolve_guest_session(session, hash_opaque_token(dead)) is None


async def test_hotel_by_slug(tenants: Tenants) -> None:
    async with SessionFactory() as session:
        assert await resolve_hotel_by_slug(session, "alpha") == tenants.a.hotel_id
        assert await resolve_hotel_by_slug(session, "charlie") is None   # неактивный
        assert await resolve_hotel_by_slug(session, "nope") is None


async def test_telegram_chat(tenants: Tenants) -> None:
    async with SessionFactory() as session:
        match = await resolve_telegram_chat(session, tenants.b.chat_id)
        assert match is not None and match.hotel_id == tenants.b.hotel_id
        assert await resolve_telegram_chat(session, tenants.c_inactive.chat_id) is None
        assert await resolve_telegram_chat(session, 42) is None


async def test_resolvers_do_not_open_tables(app_engine: AsyncEngine, tenants: Tenants) -> None:
    """Зная точный хеш, напрямую в room_tokens без тенанта всё равно ничего не видно."""
    async with as_tenant(app_engine, None) as conn:
        count = (
            await conn.execute(
                text("SELECT count(*) FROM room_tokens WHERE token_hash = :h"),
                {"h": hash_opaque_token(tenants.a.active_token)},
            )
        ).scalar_one()
    assert count == 0


async def test_app_cannot_become_resolver(app_engine: AsyncEngine) -> None:
    async with as_tenant(app_engine, None) as conn:
        with pytest.raises(DBAPIError) as exc:
            await conn.execute(text("SET ROLE hotelos_resolver"))
    assert sqlstate(exc.value) == "42501"


async def test_migrator_is_not_granted_resolver_visibility(
    migrator_engine: AsyncEngine, tenants: Tenants
) -> None:
    """Мигратор — член hotelos_resolver без INHERIT: политика resolver_lookup на него
    не действует, а FORCE RLS прячет данные даже от владельца таблиц."""
    async with AsyncSession(migrator_engine) as session:
        for table in ("hotels", "room_tokens", "guest_sessions", "requests"):
            count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
            assert count == 0, table

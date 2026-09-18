"""TenantContext / tenant_session / get_session — ORM-путь, которым пойдёт код модулей."""

import asyncio
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import TenantContext, get_current_tenant
from app.db.models import TENANT_MODELS, Hotel, Room
from app.db.session import (
    TenantContextMissingError,
    get_session,
    make_tenant_sessionmaker,
    tenant_session,
)
from tests.conftest import Tenants


def _owner_column(model):
    return model.id if model is Hotel else model.hotel_id


@pytest.mark.parametrize("model", TENANT_MODELS, ids=lambda m: m.__tablename__)
async def test_orm_select_without_filter_is_scoped(tenants: Tenants, model) -> None:
    async with tenant_session(TenantContext(tenants.a.hotel_id)) as session:
        owners = (await session.execute(select(_owner_column(model)))).scalars().all()
    assert owners
    assert set(owners) == {tenants.a.hotel_id}


async def test_get_by_primary_key_of_other_hotel_returns_none(tenants: Tenants) -> None:
    async with tenant_session(TenantContext(tenants.a.hotel_id)) as session:
        assert await session.get(Room, tenants.b.room_ids[0]) is None
        assert await session.get(Room, tenants.a.room_ids[0]) is not None


async def test_tenant_survives_intermediate_commit(tenants: Tenants) -> None:
    """commit() внутри запроса не должен «обнулять» тенанта у следующей транзакции."""
    async with tenant_session(TenantContext(tenants.a.hotel_id)) as session:
        before = (await session.execute(select(Room.hotel_id))).scalars().all()
        await session.commit()
        setting = (
            await session.execute(text("SELECT current_setting('app.hotel_id', true)"))
        ).scalar_one()
        after = (await session.execute(select(Room.hotel_id))).scalars().all()
    assert setting == str(tenants.a.hotel_id)
    assert set(before) == set(after) == {tenants.a.hotel_id}


async def test_concurrent_tenants_do_not_mix(tenants: Tenants) -> None:
    async def rooms_of(hotel_id):
        async with tenant_session(TenantContext(hotel_id)) as session:
            await session.execute(text("SELECT pg_sleep(0.05)"))
            return set((await session.execute(select(Room.hotel_id))).scalars())

    results = await asyncio.gather(
        *(rooms_of(t.hotel_id) for t in [tenants.a, tenants.b] * 5)
    )
    for owners, expected in zip(results, [tenants.a, tenants.b] * 5, strict=True):
        assert owners == {expected.hotel_id}


async def test_exception_rolls_back(tenants: Tenants) -> None:
    ctx = TenantContext(tenants.a.hotel_id)
    with pytest.raises(RuntimeError):
        async with tenant_session(ctx) as session:
            session.add(Room(hotel_id=tenants.a.hotel_id, number="rollback-me"))
            await session.flush()
            raise RuntimeError("boom")
    async with tenant_session(ctx) as session:
        count = (
            await session.execute(select(func.count()).where(Room.number == "rollback-me"))
        ).scalar_one()
    assert count == 0


async def test_scoped_session_without_tenant_fails_closed(app_engine) -> None:
    sessionmaker = make_tenant_sessionmaker(app_engine)
    async with sessionmaker() as session:
        with pytest.raises(TenantContextMissingError):
            await session.execute(select(Room))


# ── FastAPI-зависимость ─────────────────────────────────────────


def _make_app() -> FastAPI:
    app = FastAPI()

    @app.get("/rooms")
    async def list_rooms(session: Annotated[AsyncSession, Depends(get_session)]) -> list[str]:
        return sorted(str(h) for h in (await session.execute(select(Room.hotel_id))).scalars())

    @app.post("/rooms/fail")
    async def create_then_fail(session: Annotated[AsyncSession, Depends(get_session)]) -> None:
        session.add(Room(hotel_id=app.state.hotel_id, number="http-rollback"))
        await session.flush()
        raise HTTPException(409, "conflict")

    return app


async def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_get_session_scopes_to_request_tenant(tenants: Tenants) -> None:
    app = _make_app()
    app.dependency_overrides[get_current_tenant] = lambda: TenantContext(tenants.b.hotel_id)
    async with await _client(app) as client:
        response = await client.get("/rooms")
    assert response.status_code == 200
    assert set(response.json()) == {str(tenants.b.hotel_id)}


async def test_get_session_without_tenant_is_unauthorized() -> None:
    async with await _client(_make_app()) as client:
        response = await client.get("/rooms")
    assert response.status_code == 401


async def test_get_session_rolls_back_on_http_exception(tenants: Tenants) -> None:
    app = _make_app()
    app.state.hotel_id = tenants.a.hotel_id
    app.dependency_overrides[get_current_tenant] = lambda: TenantContext(tenants.a.hotel_id)
    async with await _client(app) as client:
        response = await client.post("/rooms/fail")
    assert response.status_code == 409
    async with tenant_session(TenantContext(tenants.a.hotel_id)) as session:
        count = (
            await session.execute(select(func.count()).where(Room.number == "http-rollback"))
        ).scalar_one()
    assert count == 0

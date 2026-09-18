import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.v1 import health
from app.core.config import settings
from app.main import app


@pytest.fixture
async def client():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as c:
        yield c


async def test_healthz(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_readyz(client: httpx.AsyncClient, database: str) -> None:
    response = await client.get("/api/v1/readyz")
    assert response.status_code == 200, response.json()
    assert response.json() == {"ready": True, "checks": {"postgres": "ok", "redis": "ok"}}


async def test_readyz_rejects_role_that_bypasses_rls(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    superuser_url = settings.admin_url(settings.postgres_db).set(drivername="postgresql+asyncpg")
    engine = create_async_engine(superuser_url, poolclass=NullPool)
    monkeypatch.setattr(health, "SessionFactory", async_sessionmaker(engine))
    try:
        response = await client.get("/api/v1/readyz")
    finally:
        await engine.dispose()
    assert response.status_code == 503
    assert response.json()["checks"]["postgres"] == "error: db role bypasses RLS"

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Protocol

from fastapi import Depends
from sqlalchemy import Connection, event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, SessionTransaction

from app.core.config import settings
from app.core.tenancy import TenantContext, get_current_tenant

engine = create_async_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_pre_ping=True,
    echo=False,
)

# Сессии БЕЗ тенанта: health-checks и функции-резолверы (QR/сессия/slug → отель).
# RLS при этом никуда не девается: без app.hotel_id все тенант-таблицы пусты.
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


# ── Tenant-scoped sessions ──────────────────────────────────────

TENANT_INFO_KEY = "tenant"

# SET LOCAL не принимает bind-параметры. set_config(name, value, is_local => true) —
# ровно то же самое (значение живёт до конца транзакции), но без интерполяции в SQL.
_SET_TENANT_SQL = text("SELECT set_config('app.hotel_id', :hotel_id, true)")


class TenantContextMissingError(RuntimeError):
    pass


class TenantScopedSession(Session):
    """Session, которая в начале КАЖДОЙ транзакции выставляет app.hotel_id.

    Именно на каждую, а не один раз: если код внутри запроса сделает commit(),
    следующая транзакция (autobegin) снова получит тенанта, а не выполнится «голой».
    Значение транзакционное (is_local) — после COMMIT/ROLLBACK соединение
    возвращается в пул чистым, утечки между запросами нет.
    """


@event.listens_for(TenantScopedSession, "after_begin")
def _apply_tenant(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    tenant = session.info.get(TENANT_INFO_KEY)
    if not isinstance(tenant, TenantContext):
        raise TenantContextMissingError("TenantScopedSession используется без TenantContext")
    connection.execute(_SET_TENANT_SQL, {"hotel_id": str(tenant.hotel_id)})


def make_tenant_sessionmaker(bind: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind, expire_on_commit=False, sync_session_class=TenantScopedSession
    )


class TenantRouter(Protocol):
    """Решает, в какую БД идут данные тенанта.

    MVP: все отели в одной БД (shared schema + RLS) — SharedDatabaseRouter.
    Позже крупного клиента можно вынести в отдельную БД: новая реализация
    (карта hotel_id → engine), код модулей не меняется — они получают AsyncSession.
    """

    def sessionmaker_for(self, tenant: TenantContext) -> async_sessionmaker[AsyncSession]: ...


class SharedDatabaseRouter:
    def __init__(self, bind: AsyncEngine) -> None:
        self._sessionmaker = make_tenant_sessionmaker(bind)

    def sessionmaker_for(self, tenant: TenantContext) -> async_sessionmaker[AsyncSession]:
        return self._sessionmaker


tenant_router: TenantRouter = SharedDatabaseRouter(engine)


@asynccontextmanager
async def tenant_session(
    tenant: TenantContext, router: TenantRouter | None = None
) -> AsyncIterator[AsyncSession]:
    """Unit of work в контексте тенанта: commit при успехе, rollback при исключении."""
    sessionmaker = (router or tenant_router).sessionmaker_for(tenant)
    async with sessionmaker(info={TENANT_INFO_KEY: tenant}) as session:
        yield session
        await session.commit()
    # Исключение внутри блока → commit не выполняется, AsyncSession.close() делает rollback.


def get_tenant_router() -> TenantRouter:
    return tenant_router


async def get_session(
    tenant: Annotated[TenantContext, Depends(get_current_tenant)],
    router: Annotated[TenantRouter, Depends(get_tenant_router)],
) -> AsyncIterator[AsyncSession]:
    """FastAPI-зависимость: сессия, ограниченная тенантом текущего запроса.

    Транзакция = запрос: commit после обработчика (до отправки ответа),
    rollback при любом исключении, включая HTTPException.
    """
    async with tenant_session(tenant, router) as session:
        yield session

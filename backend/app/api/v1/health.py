import time

from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.core.config import settings
from app.db.redis import redis
from app.db.session import SessionFactory

router = APIRouter(tags=["health"])
STARTED_AT = time.monotonic()

_ROLE_BYPASSES_RLS = text(
    "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user"
)


@router.get("/healthz")
async def healthz() -> dict:
    """Liveness: процесс жив. Никаких внешних зависимостей — иначе рестарт-петля."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "uptime_seconds": round(time.monotonic() - STARTED_AT, 1),
    }


@router.get("/readyz")
async def readyz(response: Response) -> dict:
    """Readiness: можем ли обслуживать трафик (PostgreSQL + Redis доступны)."""
    checks: dict[str, str] = {}

    try:
        async with SessionFactory() as session:
            bypasses_rls = (await session.execute(_ROLE_BYPASSES_RLS)).scalar_one()
        # Под суперпользователем/BYPASSRLS изоляция тенантов молча отключается.
        # Такой инстанс не должен получать трафик.
        checks["postgres"] = "error: db role bypasses RLS" if bypasses_rls else "ok"
    except Exception as exc:  # noqa: BLE001
        checks["postgres"] = f"error: {type(exc).__name__}"

    try:
        await redis.ping()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"

    ready = all(v == "ok" for v in checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return {"ready": ready, "checks": checks}

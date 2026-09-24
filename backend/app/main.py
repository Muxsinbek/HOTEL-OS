from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.errors import install_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import NoStoreMiddleware
from app.core.security import warm_up_password_hasher
from app.db.redis import redis
from app.db.session import engine
from app.modules.telegram.webhook import router as telegram_webhook_router

configure_logging(json_logs=settings.environment != "local")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await warm_up_password_hasher()
    yield
    # graceful shutdown — важно для будущего k8s
    await engine.dispose()
    await redis.aclose()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    docs_url="/docs",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

install_exception_handlers(app)

app.add_middleware(
    NoStoreMiddleware, prefixes=("/api/v1/auth", "/api/v1/staff", "/api/v1/admin")
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

app.include_router(api_router, prefix="/api/v1")
# Вебхук живёт вне /api/v1: его адрес задаётся в Telegram и содержит секрет.
app.include_router(telegram_webhook_router)


@app.get("/", include_in_schema=False)
async def root() -> dict:
    return {"service": settings.app_name, "version": settings.app_version, "docs": "/docs"}

from fastapi import APIRouter

from app.api.v1 import health

api_router = APIRouter()
api_router.include_router(health.router)


@api_router.get("/ping", tags=["health"])
async def ping() -> dict:
    return {"pong": True}

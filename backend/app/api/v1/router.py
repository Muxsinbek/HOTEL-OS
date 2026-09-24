from fastapi import APIRouter, Depends

from app.api.v1 import health
from app.modules.auth.dependencies import STAFF_GUARD, require_roles
from app.modules.auth.router import router as auth_router
from app.modules.catalog.router import admin_router as services_admin_router
from app.modules.guests.dependencies import GUEST_GUARD
from app.modules.guests.router import public_router as guest_public_router
from app.modules.guests.router import router as guest_session_router
from app.modules.requests.router import guest_router as guest_requests_router
from app.modules.requests.router import staff_events_router
from app.modules.requests.router import staff_router as staff_requests_router
from app.modules.rooms.router import admin_router as rooms_admin_router
from app.modules.rooms.router import router as rooms_router
from app.modules.staff.router import router as staff_admin_router
from app.modules.telegram.router import router as telegram_admin_router
from app.modules.telegram.router import staff_router as telegram_staff_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth_router)

# /api/v1/guest/sessions — единственная публичная ручка гостя (обмен QR на сессию).
api_router.include_router(guest_public_router)

# /api/v1/guest/** — по cookie гостевой сессии.
guest_router = APIRouter(dependencies=GUEST_GUARD)
guest_router.include_router(guest_session_router)
guest_router.include_router(guest_requests_router, prefix="/guest")

# /api/v1/staff/** — рабочие ручки персонала (любая роль).
staff_router = APIRouter(
    prefix="/staff",
    dependencies=[*STAFF_GUARD, Depends(require_roles("hotel_admin", "reception"))],
)
staff_router.include_router(rooms_router)
staff_router.include_router(staff_requests_router)
staff_router.include_router(staff_events_router)
staff_router.include_router(telegram_staff_router)

# /api/v1/admin/** — только hotel_admin.
admin_router = APIRouter(
    prefix="/admin",
    dependencies=[*STAFF_GUARD, Depends(require_roles("hotel_admin"))],
)
admin_router.include_router(staff_admin_router)
admin_router.include_router(rooms_admin_router)
admin_router.include_router(services_admin_router)
admin_router.include_router(telegram_admin_router)

api_router.include_router(guest_router)
api_router.include_router(staff_router)
api_router.include_router(admin_router)


@api_router.get("/ping", tags=["health"])
async def ping() -> dict:
    return {"pong": True}

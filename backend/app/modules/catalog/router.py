"""/api/v1/admin/services — какие услуги справочника включены у отеля."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.db.session import get_session
from app.modules.audit.service import AuditAction, record_staff_action
from app.modules.auth.dependencies import CurrentStaff, get_current_staff
from app.modules.catalog.models import HotelService, ServiceType

admin_router = APIRouter(prefix="/services", tags=["admin: services"])

DbSession = Annotated[AsyncSession, Depends(get_session)]


class HotelServiceOut(BaseModel):
    code: str
    title: dict[str, Any]          # {"en", "ru", "uz"}
    icon: str | None
    is_enabled: bool               # нет строки в hotel_services — услуга выключена
    sort_order: int


class HotelServiceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_enabled: bool
    sort_order: Annotated[int, Field(ge=0, le=1000)] | None = None


def _query():
    return (
        select(
            ServiceType.code,
            ServiceType.title,
            ServiceType.icon,
            func.coalesce(HotelService.is_enabled, False).label("is_enabled"),
            func.coalesce(HotelService.sort_order, ServiceType.sort_order).label("sort_order"),
        )
        # hotel_services под RLS: в join попадают только строки текущего отеля.
        .outerjoin(HotelService, HotelService.service_type_id == ServiceType.id)
        .where(ServiceType.is_active.is_(True))
    )


@admin_router.get("", response_model=list[HotelServiceOut])
async def list_services(session: DbSession) -> list[HotelServiceOut]:
    rows = await session.execute(_query().order_by("sort_order", ServiceType.code))
    return [HotelServiceOut.model_validate(row._asdict()) for row in rows]


@admin_router.put("/{code}", response_model=HotelServiceOut)
async def update_service(
    code: str,
    payload: HotelServiceUpdate,
    request: Request,
    staff: Annotated[CurrentStaff, Depends(get_current_staff)],
    session: DbSession,
) -> HotelServiceOut:
    service_type = (
        await session.execute(
            select(ServiceType).where(ServiceType.code == code, ServiceType.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if service_type is None:
        raise NotFound("Service not found")

    sort_order = payload.sort_order if payload.sort_order is not None else service_type.sort_order
    stmt = pg_insert(HotelService).values(
        hotel_id=staff.hotel_id,
        service_type_id=service_type.id,
        is_enabled=payload.is_enabled,
        sort_order=sort_order,
    )
    update_set: dict[str, Any] = {"is_enabled": stmt.excluded.is_enabled, "updated_at": func.now()}
    if payload.sort_order is not None:
        update_set["sort_order"] = stmt.excluded.sort_order
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[HotelService.hotel_id, HotelService.service_type_id], set_=update_set
        )
    )
    record_staff_action(
        session, request, hotel_id=staff.hotel_id, staff_user_id=staff.staff_user_id,
        action=AuditAction.HOTEL_SERVICE_UPDATED, entity_type="service_type",
        entity_id=service_type.id, data={"code": code, **payload.model_dump(exclude_none=True)},
    )
    row = (await session.execute(_query().where(ServiceType.id == service_type.id))).one()
    return HotelServiceOut.model_validate(row._asdict())

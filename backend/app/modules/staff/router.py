from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.core.request_meta import ip_hash, user_agent
from app.db.session import get_session
from app.modules.audit import service as audit
from app.modules.audit.service import AuditAction
from app.modules.auth.dependencies import CurrentStaff, get_current_staff
from app.modules.auth.sessions import StaffSessionStore, get_session_store
from app.modules.requests.models import ActorType
from app.modules.staff.models import StaffRole, StaffUser

router = APIRouter(prefix="/staff", tags=["admin: staff"])

DbSession = Annotated[AsyncSession, Depends(get_session)]


class StaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    role: StaffRole
    is_active: bool
    locale: str
    last_login_at: datetime | None
    locked_until: datetime | None


@router.get("", response_model=list[StaffOut])
async def list_staff(session: DbSession) -> list[StaffUser]:
    return list((await session.execute(select(StaffUser).order_by(StaffUser.email))).scalars())


@router.post("/{staff_id}/deactivate", response_model=StaffOut)
async def deactivate_staff(
    staff_id: UUID,
    request: Request,
    admin: Annotated[CurrentStaff, Depends(get_current_staff)],
    session: DbSession,
    store: Annotated[StaffSessionStore, Depends(get_session_store)],
) -> StaffUser:
    if staff_id == admin.staff_user_id:
        raise Conflict("You cannot deactivate yourself")
    # Сотрудник другого отеля для RLS не существует → 404, а не 403.
    user = (
        await session.execute(select(StaffUser).where(StaffUser.id == staff_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        raise NotFound()
    if user.is_active:
        user.is_active = False
        await session.flush()
        revoked = await store.revoke_all(user.id)
        audit.record(
            session, hotel_id=admin.hotel_id, action=AuditAction.DEACTIVATED,
            actor_type=ActorType.STAFF, actor_staff_id=admin.staff_user_id,
            entity_type="staff_user", entity_id=user.id, data={"revoked_sessions": revoked},
            ip_hash=ip_hash(request), user_agent=user_agent(request),
        )
    return user

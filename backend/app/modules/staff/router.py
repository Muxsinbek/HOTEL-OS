<<<<<<< HEAD
"""/api/v1/admin/staff — управление персоналом отеля (только hotel_admin)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.core.security import hash_password_async
from app.db.session import get_session
from app.modules.audit.service import AuditAction, record_staff_action
from app.modules.auth.dependencies import CurrentStaff, get_current_staff
from app.modules.auth.service import clear_login_protection
from app.modules.auth.sessions import StaffSessionStore, get_session_store
from app.modules.hotels.models import Hotel
from app.modules.staff import service
from app.modules.staff.models import StaffRole, StaffUser
from app.modules.staff.schemas import (
    PasswordReset,
    PasswordResetResult,
    StaffCreate,
    StaffCreated,
    StaffOut,
    StaffUpdate,
)
=======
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
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

router = APIRouter(prefix="/staff", tags=["admin: staff"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
<<<<<<< HEAD
Admin = Annotated[CurrentStaff, Depends(get_current_staff)]
Store = Annotated[StaffSessionStore, Depends(get_session_store)]


def _audit(
    session: AsyncSession, request: Request, admin: CurrentStaff, action: AuditAction,
    user: StaffUser, **data,
) -> None:
    record_staff_action(
        session, request, hotel_id=admin.hotel_id, staff_user_id=admin.staff_user_id,
        action=action, entity_type="staff_user", entity_id=user.id, data=data,
    )
=======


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
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f


@router.get("", response_model=list[StaffOut])
async def list_staff(session: DbSession) -> list[StaffUser]:
    return list((await session.execute(select(StaffUser).order_by(StaffUser.email))).scalars())


<<<<<<< HEAD
@router.post("", response_model=StaffCreated, status_code=status.HTTP_201_CREATED)
async def create_staff(
    payload: StaffCreate, request: Request, admin: Admin, session: DbSession
) -> StaffCreated:
    exists = (
        await session.execute(select(StaffUser.id).where(StaffUser.email == payload.email))
    ).first()
    if exists is not None:
        raise Conflict("Staff member with this email already exists")

    temporary = None
    if payload.password is None:
        temporary = service.generate_temporary_password()
        password = temporary
    else:
        service.ensure_password_allowed(payload.password, email=payload.email)
        password = payload.password

    user = StaffUser(
        hotel_id=admin.hotel_id,
        email=payload.email,
        full_name=payload.full_name,
        role=payload.role,
        locale=payload.locale,
        password_hash=await hash_password_async(password),
    )
    session.add(user)
    await session.flush()
    _audit(session, request, admin, AuditAction.STAFF_CREATED, user, role=user.role.value)
    return StaffCreated(staff=StaffOut.model_validate(user), temporary_password=temporary)


@router.patch("/{staff_id}", response_model=StaffOut)
async def update_staff(
    staff_id: UUID, payload: StaffUpdate, request: Request, admin: Admin, session: DbSession
) -> StaffUser:
    user = await service.staff_for_update(session, staff_id)
    changes = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    demoted = (
        changes.get("role") not in (None, StaffRole.HOTEL_ADMIN)
        and user.role is StaffRole.HOTEL_ADMIN
        and user.is_active
    )
    if demoted:
        await service.ensure_admin_remains(session, without=user.id)
    for field, value in changes.items():
        setattr(user, field, value)
    await session.flush()
    # Роль вступает в силу на следующем же запросе: get_current_staff читает её из БД.
    _audit(
        session, request, admin, AuditAction.STAFF_UPDATED, user,
        changes={k: str(v) for k, v in changes.items()},
    )
    return user


@router.post("/{staff_id}/deactivate", response_model=StaffOut)
async def deactivate_staff(
    staff_id: UUID, request: Request, admin: Admin, session: DbSession, store: Store
) -> StaffUser:
    if staff_id == admin.staff_user_id:
        raise Conflict("You cannot deactivate yourself")
    user = await service.staff_for_update(session, staff_id)
    if user.is_active:
        if user.role is StaffRole.HOTEL_ADMIN:
            await service.ensure_admin_remains(session, without=user.id)
        user.is_active = False
        await session.flush()
        revoked = await store.revoke_all(user.id)
        _audit(session, request, admin, AuditAction.DEACTIVATED, user, revoked_sessions=revoked)
    return user


@router.post("/{staff_id}/activate", response_model=StaffOut)
async def activate_staff(
    staff_id: UUID, request: Request, admin: Admin, session: DbSession
) -> StaffUser:
    user = await service.staff_for_update(session, staff_id)
    if not user.is_active:
        user.is_active = True
        await session.flush()
        _audit(session, request, admin, AuditAction.ACTIVATED, user)
    return user


@router.post("/{staff_id}/unlock", response_model=StaffOut)
async def unlock_staff(
    staff_id: UUID, request: Request, admin: Admin, session: DbSession
) -> StaffUser:
    """Снять блокировку входа: в БД и состояние защиты от перебора в Redis."""
    user = await service.staff_for_update(session, staff_id)
    was_locked = user.locked_until is not None
    user.locked_until = None
    user.failed_attempts = 0
    await session.flush()
    hotel = await session.get(Hotel, admin.hotel_id)
    assert hotel is not None
    await clear_login_protection(hotel_slug=hotel.slug, email=user.email)
    _audit(session, request, admin, AuditAction.UNLOCKED, user, was_locked=was_locked)
    return user


@router.post("/{staff_id}/reset-password", response_model=PasswordResetResult)
async def reset_staff_password(
    staff_id: UUID, payload: PasswordReset, request: Request, admin: Admin, session: DbSession,
    store: Store,
) -> PasswordResetResult:
    """Новый пароль сотруднику (забыл — почты для сброса пока нет). Все его сессии
    завершаются, блокировка входа снимается."""
    if staff_id == admin.staff_user_id:
        raise Conflict("Use /auth/password/change for your own password")
    user = await service.staff_for_update(session, staff_id)

    temporary = None
    if payload.password is None:
        temporary = service.generate_temporary_password()
        password = temporary
    else:
        service.ensure_password_allowed(payload.password, email=user.email)
        password = payload.password

    user.password_hash = await hash_password_async(password)
    user.locked_until = None
    user.failed_attempts = 0
    await session.flush()
    revoked = await store.revoke_all(user.id)
    hotel = await session.get(Hotel, admin.hotel_id)
    assert hotel is not None
    await clear_login_protection(hotel_slug=hotel.slug, email=user.email)
    _audit(session, request, admin, AuditAction.PASSWORD_RESET, user, revoked_sessions=revoked)
    return PasswordResetResult(temporary_password=temporary, revoked_sessions=revoked)
=======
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
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

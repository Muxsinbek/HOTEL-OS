import secrets
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound, WeakPassword
from app.core.password_policy import password_problems
from app.modules.staff.models import StaffRole, StaffUser


def generate_temporary_password() -> str:
    """16 символов base64url (~96 бит): надиктовать можно, подобрать — нет."""
    while True:
        candidate = secrets.token_urlsafe(12)
        if not password_problems(candidate, email=""):
            return candidate


def ensure_password_allowed(password: str, *, email: str) -> None:
    if problems := password_problems(password, email=email):
        raise WeakPassword(details={"reasons": problems})


async def staff_for_update(session: AsyncSession, staff_id: UUID) -> StaffUser:
    # Сотрудник другого отеля для RLS не существует → 404, а не 403.
    user = (
        await session.execute(select(StaffUser).where(StaffUser.id == staff_id).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        raise NotFound("Staff member not found")
    return user


async def ensure_admin_remains(session: AsyncSession, *, without: UUID) -> None:
    """В отеле должен остаться хотя бы один активный hotel_admin — иначе управлять
    персоналом, номерами и QR станет некому (платформенных ролей пока нет)."""
    others = (
        await session.execute(
            select(func.count()).where(
                StaffUser.role == StaffRole.HOTEL_ADMIN,
                StaffUser.is_active.is_(True),
                StaffUser.id != without,
            )
        )
    ).scalar_one()
    if others == 0:
        raise Conflict("At least one active hotel_admin must remain")

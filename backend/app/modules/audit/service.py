from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditLog
from app.modules.requests.models import ActorType


class AuditAction(StrEnum):
    LOGIN_SUCCESS = "staff.login.success"
    LOGIN_FAILED = "staff.login.failed"
    LOGOUT = "staff.logout"
    LOGOUT_ALL = "staff.logout_all"
    PASSWORD_CHANGED = "staff.password_changed"
    LOCKED = "staff.locked"
    DEACTIVATED = "staff.deactivated"


def record(
    session: AsyncSession,
    *,
    hotel_id: UUID,
    action: AuditAction,
    actor_type: ActorType,
    actor_staff_id: UUID | None = None,
    entity_type: str | None = None,
    entity_id: UUID | None = None,
    data: dict[str, Any] | None = None,
    ip_hash: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Добавить запись в audit_log в текущей (тенант-)сессии; коммит — вместе с ней."""
    session.add(
        AuditLog(
            hotel_id=hotel_id,
            action=action,
            actor_type=actor_type,
            actor_staff_id=actor_staff_id,
            entity_type=entity_type,
            entity_id=entity_id,
            data=data or {},
            ip_hash=ip_hash,
            user_agent=user_agent,
        )
    )

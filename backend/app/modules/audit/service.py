from enum import StrEnum
from typing import Any
from uuid import UUID

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.request_meta import ip_hash, user_agent
from app.modules.audit.models import AuditLog
from app.modules.requests.models import ActorType


class AuditAction(StrEnum):
    # вход и сессии
    LOGIN_SUCCESS = "staff.login.success"
    LOGIN_FAILED = "staff.login.failed"
    LOGOUT = "staff.logout"
    LOGOUT_ALL = "staff.logout_all"
    PASSWORD_CHANGED = "staff.password_changed"
    LOCKED = "staff.locked"
    # управление персоналом
    STAFF_CREATED = "staff.created"
    STAFF_UPDATED = "staff.updated"
    DEACTIVATED = "staff.deactivated"
    ACTIVATED = "staff.activated"
    UNLOCKED = "staff.unlocked"
    PASSWORD_RESET = "staff.password_reset"
    # номера и QR
    ROOM_CREATED = "room.created"
    ROOM_UPDATED = "room.updated"
    ROOM_DELETED = "room.deleted"
    ROOM_TOKEN_ISSUED = "room_token.issued"
    ROOM_TOKEN_REVOKED = "room_token.revoked"
    ROOM_CHECKOUT = "room.checkout"
    QR_PLATES_REDOWNLOADED = "qr_plates.redownloaded"
    # услуги
    HOTEL_SERVICE_UPDATED = "hotel_service.updated"
    # Telegram
    TELEGRAM_CODE_ISSUED = "telegram.code_issued"
    TELEGRAM_CHAT_LINKED = "telegram.chat_linked"
    TELEGRAM_CHAT_UNLINKED = "telegram.chat_unlinked"
    TELEGRAM_STAFF_LINKED = "telegram.staff_linked"
    # Кнопку нажал аккаунт без привязки к сотруднику: действие выполнено от имени отеля.
    TELEGRAM_ACTION_UNLINKED = "telegram.action_unlinked"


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


def record_staff_action(
    session: AsyncSession,
    request: Request,
    *,
    hotel_id: UUID,
    staff_user_id: UUID,
    action: AuditAction,
    entity_type: str,
    entity_id: UUID,
    data: dict[str, Any] | None = None,
) -> None:
    """Действие сотрудника в админке: актор, IP-хеш и UA берутся из запроса."""
    record(
        session,
        hotel_id=hotel_id,
        action=action,
        actor_type=ActorType.STAFF,
        actor_staff_id=staff_user_id,
        entity_type=entity_type,
        entity_id=entity_id,
        data=data,
        ip_hash=ip_hash(request),
        user_agent=user_agent(request),
    )

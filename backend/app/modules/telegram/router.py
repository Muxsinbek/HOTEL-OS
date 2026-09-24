"""Админка: привязка группы отеля и своего аккаунта к Telegram."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.db.session import get_session
from app.modules.audit.service import AuditAction, record_staff_action
from app.modules.auth.dependencies import CurrentStaff, get_current_staff
from app.modules.telegram import link, service
from app.modules.telegram.models import TelegramChat

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/telegram", tags=["admin: telegram"])
# Привязка СВОЕГО аккаунта — дело любого сотрудника, а не только админа,
# поэтому /staff/telegram/me-code живёт в отдельном роутере.
staff_router = APIRouter(prefix="/telegram", tags=["staff: telegram"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
Staff = Annotated[CurrentStaff, Depends(get_current_staff)]


class LinkCode(BaseModel):
    code: str
    expires_at: datetime
    command: str        # что именно продиктовать/вставить в группу


class ChatOut(BaseModel):
    id: UUID
    chat_id: int
    title: str | None
    is_active: bool
    locale: str
    created_at: datetime


class TelegramState(BaseModel):
    chats: list[ChatOut]
    me_linked: bool     # у текущего сотрудника привязан Telegram-аккаунт


@staff_router.get("", response_model=TelegramState)
async def telegram_state(staff: Staff, session: DbSession) -> TelegramState:
    chats = list((await session.execute(select(TelegramChat))).scalars())
    linked = await service.staff_telegram_id(session, staff.staff_user_id)
    return TelegramState(
        chats=[ChatOut.model_validate(chat, from_attributes=True) for chat in chats],
        me_linked=linked is not None,
    )


@router.post("/link-code", response_model=LinkCode)
async def issue_link_code(request: Request, staff: Staff, session: DbSession) -> LinkCode:
    """Код для команды /link в группе отеля. Одноразовый, 15 минут."""
    code, expires_at = await link.issue_group_code(staff.hotel_id)
    record_staff_action(
        session, request, hotel_id=staff.hotel_id, staff_user_id=staff.staff_user_id,
        action=AuditAction.TELEGRAM_CODE_ISSUED, entity_type="telegram_chat", entity_id=None,
        data={"kind": "group"},
    )
    log.info("telegram.code_issued", hotel_id=str(staff.hotel_id), kind="group")
    return LinkCode(code=code, expires_at=expires_at, command=f"/link {code}")


@staff_router.post("/me-code", response_model=LinkCode)
async def issue_me_code(request: Request, staff: Staff, session: DbSession) -> LinkCode:
    """Код для команды /me: подписывает нажатия кнопок именем сотрудника."""
    code, expires_at = await link.issue_staff_code(staff.hotel_id, staff.staff_user_id)
    record_staff_action(
        session, request, hotel_id=staff.hotel_id, staff_user_id=staff.staff_user_id,
        action=AuditAction.TELEGRAM_CODE_ISSUED, entity_type="staff_user",
        entity_id=staff.staff_user_id, data={"kind": "staff"},
    )
    return LinkCode(code=code, expires_at=expires_at, command=f"/me {code}")


@router.delete("/chats/{chat_id}", response_model=TelegramState)
async def unlink_chat(
    chat_id: UUID, request: Request, staff: Staff, session: DbSession
) -> TelegramState:
    """Отвязать группу: бот перестаёт писать туда заявки."""
    chat = await session.get(TelegramChat, chat_id)
    if chat is None:
        raise NotFound("Telegram chat not found")
    chat.is_active = False
    await session.flush()
    record_staff_action(
        session, request, hotel_id=staff.hotel_id, staff_user_id=staff.staff_user_id,
        action=AuditAction.TELEGRAM_CHAT_UNLINKED, entity_type="telegram_chat",
        entity_id=chat.id, data={"chat_id": chat.chat_id},
    )
    return await telegram_state(staff, session)

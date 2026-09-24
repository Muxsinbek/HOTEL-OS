"""Эскалация зависших заявок.

new без ответа 10 минут — повтор в группу, 30 минут — личное сообщение администратору.
Расписание живёт в БД, а не в таймерах процесса: воркер перезапустили — ничего не
потерялось и ничего не продублировалось. Факт эскалации — событие в request_events
(append-only), оно же и защита от повтора.

Порядок важен: сначала событие в БД (commit), потом задание в очередь. Если Redis
в этот момент лежит, эскалация пропадёт — но лучше пропустить напоминание, чем
разбудить группу пять раз подряд, когда Redis вернётся.
"""

from uuid import UUID

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tenancy import TenantContext
from app.db.session import SessionFactory, tenant_session
from app.modules.requests.models import (
    ActorType,
    Request,
    RequestEvent,
    RequestEventType,
    RequestStatus,
)
from app.modules.telegram import jobs

log = structlog.get_logger(__name__)

ESCALATION_KEY = "escalation"

MINUTES = {
    "reminder": lambda: settings.escalation_reminder_minutes,
    "admin": lambda: settings.escalation_admin_minutes,
}


async def candidates() -> list[tuple[UUID, UUID, str]]:
    """Зависшие заявки всех отелей: (отель, заявка, уровень).

    Контекста тенанта здесь нет и быть не может — функция SECURITY DEFINER (0007).
    """
    async with SessionFactory() as session:
        rows = await session.execute(
            text(
                "SELECT hotel_id, request_id, level "
                "FROM escalation_candidates(:reminder, :admin)"
            ),
            {
                "reminder": settings.escalation_reminder_minutes,
                "admin": settings.escalation_admin_minutes,
            },
        )
        return [(UUID(str(h)), UUID(str(r)), level) for h, r, level in rows]


async def _claim(session: AsyncSession, request_id: UUID, level: str) -> bool:
    """Записать факт эскалации, если её ещё не было. False — уже эскалировали.

    Строка заявки берётся FOR UPDATE: два воркера не разбудят группу дважды.
    """
    request = (
        await session.execute(
            select(Request).where(Request.id == request_id).with_for_update()
        )
    ).scalar_one_or_none()
    if request is None or request.status is not RequestStatus.NEW:
        return False

    already = (
        await session.execute(
            select(RequestEvent.id).where(
                RequestEvent.request_id == request_id,
                RequestEvent.event_type == RequestEventType.COMMENT,
                RequestEvent.data[ESCALATION_KEY].astext == level,
            )
        )
    ).first()
    if already is not None:
        return False

    session.add(
        RequestEvent(
            hotel_id=request.hotel_id,
            request_id=request.id,
            event_type=RequestEventType.COMMENT,
            actor_type=ActorType.SYSTEM,
            data={ESCALATION_KEY: level, "minutes": MINUTES[level]()},
        )
    )
    await session.flush()
    return True


async def run_once() -> int:
    """Один проход планировщика. Возвращает число поставленных эскалаций."""
    queued = 0
    for hotel_id, request_id, level in await candidates():
        async with tenant_session(TenantContext(hotel_id)) as session:
            claimed = await _claim(session, request_id, level)
        if not claimed:
            continue
        await jobs.escalate(hotel_id, request_id, level, MINUTES[level]())
        queued += 1
        log.info(
            "telegram.escalated",
            hotel_id=str(hotel_id), request_id=str(request_id), level=level,
        )
    return queued

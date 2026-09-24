"""Задания воркера: что именно отправляется в Telegram и когда.

Правило: ручка только ставит задание (после commit), а всю работу — перевод, разметку,
отправку, повтор — делает воркер. Падение Telegram не должно ронять создание заявки.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog

from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.modules.requests.models import RequestStatus
from app.modules.telegram import link, messages, outbox, service
from app.modules.telegram.api import BotApi
from app.modules.telegram.translator import Translator, translate_payload

log = structlog.get_logger(__name__)

CREATED = "request.created"
STATUS = "request.status"
REMINDER = "escalation.reminder"
ADMIN = "escalation.admin"


def _job(kind: str, hotel_id: UUID, request_id: UUID, **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "hotel_id": str(hotel_id), "request_id": str(request_id), **extra}


async def notify_created(hotel_id: UUID, request_id: UUID) -> None:
    await outbox.enqueue(_job(CREATED, hotel_id, request_id))


async def notify_status(hotel_id: UUID, request_id: UUID) -> None:
    await outbox.enqueue(_job(STATUS, hotel_id, request_id))


async def escalate(hotel_id: UUID, request_id: UUID, level: str, minutes: int) -> None:
    kind = REMINDER if level == "reminder" else ADMIN
    await outbox.enqueue(_job(kind, hotel_id, request_id, minutes=minutes))


async def _translated(
    session: Any, translator: Translator, card: service.RequestCard
) -> dict[str, Any] | None:
    """Перевод комментария гостя на язык отеля; уже переведённое не переводим заново."""
    if card.translation is not None:
        return card.translation
    translation = await translate_payload(
        translator, card.payload, source=card.locale, target=card.hotel_locale
    )
    if translation is not None:
        await service.save_translation(session, card.request_id, translation)
    return translation


def _text(card: service.RequestCard, translation: Any, locale: str, overdue: int | None) -> str:
    return messages.request_text(
        number=card.number,
        room_number=card.room_number,
        service_title=card.service_title,
        form_schema=card.form_schema,
        payload=card.payload,
        translation=translation,
        status=card.status,
        created_at=card.created_at,
        assignee=card.assignee,
        feedback=card.feedback,
        locale=locale,
        overdue_minutes=overdue,
    )


async def handle(job: dict[str, Any], api: BotApi, translator: Translator) -> None:
    kind = job.get("kind")
    hotel_id, request_id = UUID(job["hotel_id"]), UUID(job["request_id"])

    async with tenant_session(TenantContext(hotel_id)) as session:
        chat = await service.active_chat(session)
        card = await service.card(session, request_id)
        translation = await _translated(session, translator, card)
        admins = await service.linked_admins(session) if kind == ADMIN else []

    if chat is None and kind != ADMIN:
        # Группа не привязана — заявка живёт в дашборде, и это нормальный режим работы.
        log.info("telegram.no_chat", hotel_id=str(hotel_id), kind=kind)
        return

    locale = chat.locale if chat else card.hotel_locale
    keyboard = messages.keyboard(
        request_id=str(request_id), status=card.status, slug=card.hotel_slug, locale=locale
    )

    if kind == CREATED:
        message_id = await api.send_message(
            chat.chat_id, _text(card, translation, locale, None), reply_markup=keyboard
        )
        await link.remember_message(request_id, chat.chat_id, message_id)
        return

    if kind == STATUS:
        known = await link.message_of(request_id)
        if known is None:
            # Сообщения не было (бота привязали позже) — редактировать нечего.
            return
        chat_id, message_id = known
        await api.edit_message_text(
            chat_id, message_id, _text(card, translation, locale, None), reply_markup=keyboard
        )
        return

    if kind in (REMINDER, ADMIN):
        if card.status is not RequestStatus.NEW:
            # Пока задание лежало в очереди, заявку взяли — будить уже некого.
            log.info("telegram.escalation_skipped", request_id=str(request_id), kind=kind)
            return
        minutes = int(job.get("minutes", 0))
        text = _text(card, translation, locale, minutes)
        if kind == REMINDER:
            known = await link.message_of(request_id)
            await api.send_message(
                chat.chat_id,
                text,
                reply_markup=keyboard,
                reply_to_message_id=known[1] if known else None,
            )
            return
        for admin in admins:
            await api.send_message(admin.telegram_user_id, text, reply_markup=keyboard)
        if not admins:
            log.info("telegram.no_linked_admin", hotel_id=str(hotel_id))
        return

    log.warning("telegram.unknown_job", kind=kind)


async def run_once(api: BotApi, translator: Translator, *, block_seconds: float = 1.0) -> bool:
    """Одно задание из очереди. True — что-то сделали (тесты гоняют по шагам)."""
    await outbox.promote_due()
    job = await outbox.take(block_seconds)
    if job is None:
        return False
    started = datetime.now(UTC)
    try:
        await handle(job, api, translator)
    except Exception as error:  # noqa: BLE001 — любая ошибка доставки лечится повтором
        retry_after = getattr(error, "retry_after", None)
        log.warning("telegram.job_failed", kind=job.get("kind"), error=str(error))
        await outbox.defer(job, retry_after=retry_after)
    else:
        log.info(
            "telegram.job_done",
            kind=job.get("kind"),
            ms=int((datetime.now(UTC) - started).total_seconds() * 1000),
        )
    return True

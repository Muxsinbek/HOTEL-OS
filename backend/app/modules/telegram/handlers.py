"""Обработка апдейтов бота: команды в группе и нажатия кнопок.

Переходы статусов идут через тот же requests.service.transition, что и дашборд.
Своей логики переходов здесь нет и быть не должно: иначе «Выполнено» в Telegram
однажды начнёт делать не то, что та же кнопка в браузере.
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import structlog

from app.core.tenancy import TenantContext
from app.db.resolvers import resolve_telegram_chat
from app.db.session import SessionFactory, tenant_session
from app.modules.audit.service import AuditAction, record
from app.modules.requests import events as request_events
from app.modules.requests import service as requests_service
from app.modules.requests.models import ActorType, RequestStatus
from app.modules.requests.state import InvalidTransition
from app.modules.telegram import jobs, link, service
from app.modules.telegram.api import BotApi

log = structlog.get_logger(__name__)

ACTIONS: dict[str, RequestStatus] = {
    "accept": RequestStatus.ACCEPTED,
    "done": RequestStatus.DONE,
}

REPLY: dict[str, dict[str, str]] = {
    "linked": {
        "ru": "Группа привязана к отелю «{hotel}». Заявки будут приходить сюда.",
        "en": "Linked to «{hotel}». Requests will arrive here.",
        "uz": "«{hotel}» mehmonxonasiga bog'landi. Arizalar shu yerga keladi.",
    },
    "bad_code": {
        "ru": "Код не подошёл: он одноразовый и живёт 15 минут. Попросите новый в админке.",
        "en": "Code rejected: it is single-use and expires in 15 minutes. Ask for a new one.",
        "uz": "Kod noto'g'ri: u bir martalik va 15 daqiqa amal qiladi. Yangisini so'rang.",
    },
    "me_linked": {
        "ru": "Готово, {name}: кнопки будут подписаны вашим именем.",
        "en": "Done, {name}: your presses will be signed with your name.",
        "uz": "Tayyor, {name}: tugmalar ismingiz bilan imzolanadi.",
    },
    "unknown_chat": {
        "ru": "Эта группа не привязана ни к одному отелю. Начните с /link КОД.",
        "en": "This group is not linked to a hotel yet. Start with /link CODE.",
        "uz": "Bu guruh hech bir mehmonxonaga bog'lanmagan. /link KOD bilan boshlang.",
    },
    "accepted": {"ru": "Принято", "en": "Accepted", "uz": "Qabul qilindi"},
    "done": {"ru": "Выполнено", "en": "Done", "uz": "Bajarildi"},
    "too_late": {
        "ru": "Заявка уже закрыта",
        "en": "The request is already closed",
        "uz": "Ariza allaqachon yopilgan",
    },
}


def reply(key: str, locale: str, **values: Any) -> str:
    template = REPLY[key].get(locale) or REPLY[key]["en"]
    return template.format(**values) if values else template


def _command(text: str) -> tuple[str, str]:
    """«/link ABC123@hotelos_bot» → («/link», «ABC123»)."""
    parts = text.strip().split(maxsplit=1)
    command = parts[0].split("@", 1)[0].lower()
    return command, (parts[1].strip() if len(parts) > 1 else "")


async def _chat_hotel(chat_id: int):
    async with SessionFactory() as session:
        return await resolve_telegram_chat(session, chat_id)


async def handle_update(update: dict[str, Any], api: BotApi) -> None:
    if message := update.get("message"):
        await _handle_message(message, api)
    elif callback := update.get("callback_query"):
        await _handle_callback(callback, api)


# ── Команды ─────────────────────────────────────────────────────


async def _handle_message(message: dict[str, Any], api: BotApi) -> None:
    chat_id = int(message.get("chat", {}).get("id", 0))
    text = message.get("text") or ""
    if not chat_id or not text.startswith("/"):
        return
    command, argument = _command(text)

    if command == "/link":
        await _link_group(chat_id, argument, message, api)
    elif command == "/me":
        await _link_staff(chat_id, argument, message, api)
    elif command in ("/start", "/help") and await _chat_hotel(chat_id) is None:
        await api.send_message(chat_id, reply("unknown_chat", "ru"))


async def _link_group(chat_id: int, code: str, message: dict[str, Any], api: BotApi) -> None:
    """/link КОД в группе: код одноразовый и живёт 15 минут."""
    hotel_id = await link.consume_group_code(code) if code else None
    if hotel_id is None:
        await api.send_message(chat_id, reply("bad_code", "ru"))
        return

    title = message.get("chat", {}).get("title")
    async with tenant_session(TenantContext(hotel_id)) as session:
        chat = await service.link_chat(session, hotel_id=hotel_id, chat_id=chat_id, title=title)
        hotel_name = await service.hotel_name(session)
        record(
            session,
            hotel_id=hotel_id,
            action=AuditAction.TELEGRAM_CHAT_LINKED,
            actor_type=ActorType.TELEGRAM,
            entity_type="telegram_chat",
            entity_id=chat.id,
            data={"chat_id": chat_id, "title": title},
        )
        locale = chat.locale
    await api.send_message(chat_id, reply("linked", locale, hotel=hotel_name))
    log.info("telegram.chat_linked", hotel_id=str(hotel_id), chat_id=chat_id)


async def _link_staff(chat_id: int, code: str, message: dict[str, Any], api: BotApi) -> None:
    """/me КОД: привязка своего аккаунта. Код выдаёт админка конкретному сотруднику."""
    telegram_user_id = int(message.get("from", {}).get("id", 0))
    claim = await link.consume_staff_code(code) if code and telegram_user_id else None
    if claim is None:
        await api.send_message(chat_id, reply("bad_code", "ru"))
        return

    hotel_id, staff_user_id = claim
    async with tenant_session(TenantContext(hotel_id)) as session:
        staff = await service.link_staff(
            session, staff_user_id=staff_user_id, telegram_user_id=telegram_user_id
        )
        record(
            session,
            hotel_id=hotel_id,
            action=AuditAction.TELEGRAM_STAFF_LINKED,
            actor_type=ActorType.TELEGRAM,
            actor_staff_id=staff.id,
            entity_type="staff_user",
            entity_id=staff.id,
            data={"telegram_user_id": telegram_user_id},
        )
        name, locale = staff.full_name, staff.locale
    await api.send_message(chat_id, reply("me_linked", locale, name=name))
    log.info("telegram.staff_linked", hotel_id=str(hotel_id), staff_user_id=str(staff_user_id))


# ── Кнопки ──────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Done:
    changed: bool
    request_id: UUID
    guest_session_id: UUID | None
    room_id: UUID
    number: int
    status: RequestStatus
    service_code: str


async def _handle_callback(callback: dict[str, Any], api: BotApi) -> None:
    """Кнопки «Принял» / «Выполнено» под сообщением о заявке."""
    action, _, raw_id = (callback.get("data") or "").partition(":")
    chat_id = int(callback.get("message", {}).get("chat", {}).get("id", 0))
    callback_id = str(callback.get("id", ""))
    if action not in ACTIONS or not chat_id:
        return
    try:
        request_id = UUID(raw_id)
    except ValueError:
        return

    match = await _chat_hotel(chat_id)
    if match is None:
        await api.answer_callback_query(callback_id, reply("unknown_chat", "ru"))
        return

    telegram_user_id = int(callback.get("from", {}).get("id", 0))
    target = ACTIONS[action]
    result = await _apply(match.hotel_id, request_id, target, telegram_user_id)
    if result is None:
        await api.answer_callback_query(callback_id, reply("too_late", "ru"))
        return

    await api.answer_callback_query(
        callback_id, reply("accepted" if target is RequestStatus.ACCEPTED else "done", "ru")
    )
    if not result.changed:
        return
    # Шина и Telegram — после коммита: дашборд не должен увидеть статус, которого
    # ещё нет в БД, а сообщение в группе правится тем же воркером, что и обычно.
    await request_events.publish(
        match.hotel_id,
        event=request_events.STATUS_CHANGED,
        request_id=result.request_id,
        guest_session_id=result.guest_session_id,
        room_id=result.room_id,
        number=result.number,
        status=result.status,
        service_code=result.service_code,
    )
    await jobs.notify_status(match.hotel_id, result.request_id)


async def _apply(
    hotel_id: UUID, request_id: UUID, target: RequestStatus, telegram_user_id: int
) -> _Done | None:
    """Переход через общую state machine. None — переход запрещён (заявка закрыта)."""
    async with tenant_session(TenantContext(hotel_id)) as session:
        staff = await service.staff_by_telegram(session, telegram_user_id)
        try:
            request, changed = await requests_service.transition(
                session,
                request_id=request_id,
                target=target,
                actor_type=ActorType.TELEGRAM,
                by_staff_id=staff.id if staff else None,
                data={"telegram_user_id": telegram_user_id, "linked": staff is not None},
            )
        except InvalidTransition:
            return None

        if staff is None:
            # Ночью в группе может не быть ни одного привязанного аккаунта: действие
            # выполняем от имени отеля, но след в аудите оставляем поимённый.
            record(
                session,
                hotel_id=hotel_id,
                action=AuditAction.TELEGRAM_ACTION_UNLINKED,
                actor_type=ActorType.TELEGRAM,
                entity_type="request",
                entity_id=request_id,
                data={
                    "telegram_user_id": telegram_user_id,
                    "to_status": target.value,
                    "changed": changed,
                },
            )
        row = await requests_service.get_for_staff(session, request_id)
        return _Done(
            changed=changed,
            request_id=request.id,
            guest_session_id=request.guest_session_id,
            room_id=request.room_id,
            number=request.number,
            status=request.status,
            service_code=row[2],
        )

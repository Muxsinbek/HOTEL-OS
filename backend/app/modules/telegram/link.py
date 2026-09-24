"""Одноразовые коды привязки и защита от повторной обработки апдейтов.

Коды живут в Redis, а не в БД: они одноразовые, короткоживущие и теряются без вреда —
админ просто нажмёт «выдать код» ещё раз. В БД попадает только результат привязки.

    tg:link:{code}    → hotel_id                    (группа отеля, /link КОД)
    tg:me:{code}      → hotel_id:staff_user_id      (свой аккаунт, /me КОД)
    tg:update:{id}    → «этот апдейт уже обработан»
    tg:msg:{request}  → chat_id:message_id          (какое сообщение править)
"""

import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.config import settings
from app.db.redis import redis

GROUP_CODE = "tg:link:{code}"
STAFF_CODE = "tg:me:{code}"
UPDATE_SEEN = "tg:update:{update_id}"
REQUEST_MESSAGE = "tg:msg:{request_id}"

# Без похожих символов: код диктуют голосом и набирают на телефоне.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
UPDATE_TTL_SECONDS = 24 * 3600
MESSAGE_TTL_SECONDS = 7 * 24 * 3600


def generate_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def _expires_at() -> datetime:
    return datetime.now(UTC) + timedelta(seconds=settings.telegram_link_code_ttl_seconds)


async def issue_group_code(hotel_id: UUID) -> tuple[str, datetime]:
    code = generate_code()
    await redis.set(
        GROUP_CODE.format(code=code), str(hotel_id), ex=settings.telegram_link_code_ttl_seconds
    )
    return code, _expires_at()


async def consume_group_code(code: str) -> UUID | None:
    """Код одноразовый: GETDEL, чтобы два одновременных /link не привязали две группы."""
    raw = await redis.getdel(GROUP_CODE.format(code=code.strip().upper()))
    return UUID(raw) if raw else None


async def issue_staff_code(hotel_id: UUID, staff_user_id: UUID) -> tuple[str, datetime]:
    code = generate_code()
    await redis.set(
        STAFF_CODE.format(code=code),
        f"{hotel_id}:{staff_user_id}",
        ex=settings.telegram_link_code_ttl_seconds,
    )
    return code, _expires_at()


async def consume_staff_code(code: str) -> tuple[UUID, UUID] | None:
    raw = await redis.getdel(STAFF_CODE.format(code=code.strip().upper()))
    if not raw:
        return None
    hotel_id, _, staff_user_id = raw.partition(":")
    return UUID(hotel_id), UUID(staff_user_id)


async def remember_update(update_id: int) -> bool:
    """True — апдейт видим впервые. Telegram повторяет доставку, пока не получит 200."""
    return bool(await redis.set(UPDATE_SEEN.format(update_id=update_id), "1", nx=True,
                                ex=UPDATE_TTL_SECONDS))


async def remember_message(request_id: UUID, chat_id: int, message_id: int) -> None:
    await redis.set(
        REQUEST_MESSAGE.format(request_id=request_id),
        f"{chat_id}:{message_id}",
        ex=MESSAGE_TTL_SECONDS,
    )


async def message_of(request_id: UUID) -> tuple[int, int] | None:
    raw = await redis.get(REQUEST_MESSAGE.format(request_id=request_id))
    if not raw:
        return None
    chat_id, _, message_id = raw.partition(":")
    return int(chat_id), int(message_id)

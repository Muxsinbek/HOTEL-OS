"""Живые события заявок: Redis pub/sub → SSE.

Канал один на отель (`events:hotel:{id}`), а не на заявку и не на гостя: дашборд
ресепшена подпишется на него же, без второго механизма. Гостевой поток отбрасывает
чужие события по `guest_session_id` — в комнате гостя это единицы сообщений в сутки.

Pub/sub ничего не хранит: подписчик, который был отключён, события не получит.
Поэтому поток начинается со снимка текущих статусов, а клиент после разрыва
переподключается и получает снимок заново. Историю по-прежнему держит БД
(`request_events`), а не шина.

Публиковать следует **после** commit: иначе гость увидит статус, которого в БД ещё нет.
"""

import json
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import structlog
from redis.exceptions import RedisError

from app.db.redis import redis
from app.modules.requests.models import RequestStatus

log = structlog.get_logger(__name__)

CHANNEL = "events:hotel:{hotel_id}"

STATUS_CHANGED = "request.status"
CREATED = "request.created"


def _payload(
    event: str, *, request_id: UUID, guest_session_id: UUID, number: int,
    status: RequestStatus, room_id: UUID, service_code: str,
) -> dict[str, Any]:
    return {
        "event": event,
        "request_id": str(request_id),
        "guest_session_id": str(guest_session_id),
        "room_id": str(room_id),
        "number": number,
        "status": status.value,
        "service_code": service_code,
        "at": datetime.now(UTC).isoformat(),
    }


async def publish(hotel_id: UUID, **fields: Any) -> None:
    """Событие в шину отеля. Redis лежит — заявка уже в БД, поток переживёт без события."""
    try:
        await redis.publish(CHANNEL.format(hotel_id=hotel_id), json.dumps(_payload(**fields)))
    except RedisError:
        log.warning("events.publish_failed", hotel_id=str(hotel_id), exc_info=True)


async def subscribe(
    hotel_id: UUID, *, idle_timeout: float
) -> AsyncIterator[dict[str, Any] | None]:
    """События отеля; None — за idle_timeout секунд ничего не пришло (пора heartbeat).

    Тайм-аут отдаёт сам Redis, поэтому поток не приходится будить через asyncio.wait_for
    и рвать асинхронный генератор на полуслове.
    """
    async with redis.pubsub() as pubsub:
        await pubsub.subscribe(CHANNEL.format(hotel_id=hotel_id))
        while True:
            # Без ignore_subscribe_messages: с ним подтверждение подписки приходит как
            # None и неотличимо от тишины — поток слал бы heartbeat сразу после открытия.
            message = await pubsub.get_message(timeout=idle_timeout)
            if message is None:
                yield None
                continue
            if message.get("type") != "message":
                continue
            with suppress(ValueError, TypeError):
                yield json.loads(message["data"])

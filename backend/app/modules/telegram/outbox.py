"""Очередь исходящих сообщений бота: Redis + повторы с backoff.

Зачем очередь, а не прямой вызов из ручки: Telegram лежит примерно так же часто, как
любой чужой сервис, и заявка гостя не должна от этого падать. Ручка коммитит заявку,
кладёт задание и отвечает; доставкой занимается воркер.

    tg:outbox          список готовых заданий (BLPOP)
    tg:outbox:delayed  ZSET отложенных повторов (score — когда пора)
    tg:outbox:dead     последние проваленные задания, для разбора руками

Задание идемпотентно по смыслу: повторная отправка сообщения о заявке приведёт ко
второму сообщению в группе, поэтому повторы делаются только при ошибке доставки,
а не «на всякий случай».
"""

import json
import time
from typing import Any

import structlog
from redis.exceptions import RedisError

from app.core.config import settings
from app.db.redis import redis

log = structlog.get_logger(__name__)

QUEUE = "tg:outbox"
DELAYED = "tg:outbox:delayed"
DEAD = "tg:outbox:dead"
DEAD_KEEP = 200
MAX_BACKOFF_SECONDS = 15 * 60


async def enqueue(job: dict[str, Any]) -> None:
    """Поставить задание. Redis недоступен — заявка уже в БД, сообщение теряется."""
    try:
        await redis.rpush(QUEUE, json.dumps(job))
    except RedisError:
        log.warning("telegram.enqueue_failed", kind=job.get("kind"), exc_info=True)


def backoff_seconds(attempt: int, retry_after: int | None = None) -> float:
    """2, 4, 8, 16… с потолком. retry_after от Telegram уважаем как минимум."""
    delay = min(settings.telegram_retry_base_seconds * 2**attempt, MAX_BACKOFF_SECONDS)
    return max(delay, float(retry_after or 0))


async def promote_due(now: float | None = None) -> int:
    """Отложенные повторы, которым пришло время, возвращаются в основную очередь."""
    deadline = now if now is not None else time.time()
    due = await redis.zrangebyscore(DELAYED, "-inf", deadline)
    if not due:
        return 0
    async with redis.pipeline(transaction=True) as pipe:
        pipe.zrem(DELAYED, *due)
        pipe.rpush(QUEUE, *due)
        await pipe.execute()
    return len(due)


async def take(block_seconds: float) -> dict[str, Any] | None:
    raw = await redis.blpop([QUEUE], timeout=block_seconds)
    if raw is None:
        return None
    try:
        return json.loads(raw[1])
    except ValueError:
        log.warning("telegram.job_unreadable", raw=str(raw[1])[:200])
        return None


async def defer(job: dict[str, Any], *, retry_after: int | None = None) -> None:
    """Повтор позже или в «мёртвые», если попыток больше не осталось."""
    attempt = int(job.get("attempt", 0)) + 1
    job = {**job, "attempt": attempt}
    if attempt >= settings.telegram_max_attempts:
        log.error("telegram.job_dead", kind=job.get("kind"), attempt=attempt)
        async with redis.pipeline(transaction=True) as pipe:
            pipe.lpush(DEAD, json.dumps(job))
            pipe.ltrim(DEAD, 0, DEAD_KEEP - 1)
            await pipe.execute()
        return
    delay = backoff_seconds(attempt, retry_after)
    log.info("telegram.job_retry", kind=job.get("kind"), attempt=attempt, delay=delay)
    await redis.zadd(DELAYED, {json.dumps(job): time.time() + delay})


async def queue_depth() -> tuple[int, int, int]:
    """(готовые, отложенные, мёртвые) — для /readyz и разбора инцидентов."""
    async with redis.pipeline(transaction=True) as pipe:
        pipe.llen(QUEUE)
        pipe.zcard(DELAYED)
        pipe.llen(DEAD)
        ready, delayed, dead = await pipe.execute()
    return int(ready), int(delayed), int(dead)

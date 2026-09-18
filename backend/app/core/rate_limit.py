"""Rate limiting: sliding window log в Redis (ZSET), атомарно одним Lua-скриптом.

    login_ip = RateLimit(by_client_ip, limit=10, window=60, scope="login_ip")
    @router.post("/login", dependencies=[Depends(login_ip)])

key_fn возвращает уже обезличенный ключ (keyed_hash / sha256) или None — «не лимитировать».
Время берётся из Redis (TIME), а не у инстанса API: несколько реплик с разными
часами считают одно и то же окно.
"""

import math
import secrets
from collections.abc import Awaitable, Callable

from fastapi import Request
from redis.asyncio import Redis

from app.core.errors import RateLimited
from app.core.request_meta import client_ip
from app.core.security import keyed_hash
from app.db.redis import redis

KeyFn = Callable[[Request], Awaitable[str | None]]

_SLIDING_WINDOW = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window_ms)
if redis.call('ZCARD', key) < limit then
    redis.call('ZADD', key, now, now .. ':' .. ARGV[3])
    redis.call('PEXPIRE', key, window_ms)
    return {1, 0}
end
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
return {0, tonumber(oldest[2]) + window_ms - now}
"""

KEY_PREFIX = "rl"


class RateLimit:
    """FastAPI-зависимость «не больше limit запросов за window секунд на ключ»."""

    def __init__(
        self,
        key_fn: KeyFn,
        limit: int,
        window: int,
        *,
        scope: str,
        client: Redis | None = None,
    ) -> None:
        if limit < 1 or window < 1:
            raise ValueError("limit и window должны быть положительными")
        self.key_fn = key_fn
        self.limit = limit
        self.window = window
        self.scope = scope
        self._script = (client or redis).register_script(_SLIDING_WINDOW)

    async def __call__(self, request: Request) -> None:
        key = await self.key_fn(request)
        if key is not None:
            await self.hit(key)

    async def hit(self, key: str) -> None:
        allowed, retry_ms = await self._script(
            keys=[f"{KEY_PREFIX}:{self.scope}:{key}"],
            args=[self.limit, self.window * 1000, secrets.token_hex(4)],
        )
        if not allowed:
            retry_after = max(1, math.ceil(int(retry_ms) / 1000))
            raise RateLimited(
                details={"retry_after": retry_after}, headers={"Retry-After": str(retry_after)}
            )


async def by_client_ip(request: Request) -> str:
    return keyed_hash(client_ip(request), purpose="rate_limit_ip")

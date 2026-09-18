"""Серверные сессии персонала в Redis. Не JWT: отзыв мгновенный (DEL ключа).

    staff_session:{sha256(sid)}      → JSON записи, TTL = idle (12 ч), не дальше absolute
    staff_sessions:{staff_user_id}   → SET из sha256(sid) — для logout-all/деактивации

Сырой sid живёт только в cookie клиента. В Redis, логах и в коде после
разбора cookie — только sha256(sid) (session_id / key_hash).
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from redis.asyncio import Redis

from app.core.config import settings
from app.core.security import generate_session_id, sha256_hex
from app.db.redis import redis

SESSION_KEY = "staff_session:{}"
USER_INDEX_KEY = "staff_sessions:{}"

# secrets.token_urlsafe(32) → ровно 43 символа base64url.
_SID_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True, slots=True)
class StaffSessionRecord:
    key_hash: str                 # sha256(sid); сам sid здесь не хранится
    staff_user_id: UUID
    hotel_id: UUID
    role: str                     # роль на момент входа; авторизация берёт роль из БД
    created_at: datetime
    absolute_expires_at: datetime
    ip_hash: str
    ua_hash: str

    def to_json(self) -> str:
        return json.dumps(
            {
                "staff_user_id": str(self.staff_user_id),
                "hotel_id": str(self.hotel_id),
                "role": self.role,
                "created_at": self.created_at.isoformat(),
                "absolute_expires_at": self.absolute_expires_at.isoformat(),
                "ip_hash": self.ip_hash,
                "ua_hash": self.ua_hash,
            }
        )

    @classmethod
    def from_json(cls, key_hash: str, raw: str) -> "StaffSessionRecord":
        data = json.loads(raw)
        return cls(
            key_hash=key_hash,
            staff_user_id=UUID(data["staff_user_id"]),
            hotel_id=UUID(data["hotel_id"]),
            role=data["role"],
            created_at=datetime.fromisoformat(data["created_at"]),
            absolute_expires_at=datetime.fromisoformat(data["absolute_expires_at"]),
            ip_hash=data["ip_hash"],
            ua_hash=data["ua_hash"],
        )


def session_key_hash(sid: str) -> str | None:
    """sha256(sid) для корректного по формату sid, иначе None (мусор в cookie)."""
    return sha256_hex(sid) if _SID_RE.fullmatch(sid) else None


class StaffSessionStore:
    def __init__(
        self,
        client: Redis,
        *,
        idle_ttl: int,
        absolute_ttl: int,
        touch_interval: int,
    ) -> None:
        self.client = client
        self.idle_ttl = idle_ttl
        self.absolute_ttl = absolute_ttl
        self.touch_interval = touch_interval

    async def create(
        self,
        *,
        staff_user_id: UUID,
        hotel_id: UUID,
        role: str,
        ip_hash: str,
        ua_hash: str,
    ) -> tuple[str, StaffSessionRecord]:
        """Новая сессия. Возвращает (сырой sid для cookie, запись)."""
        sid = generate_session_id()
        now = datetime.now(UTC)
        record = StaffSessionRecord(
            key_hash=sha256_hex(sid),
            staff_user_id=staff_user_id,
            hotel_id=hotel_id,
            role=role,
            created_at=now,
            absolute_expires_at=now + timedelta(seconds=self.absolute_ttl),
            ip_hash=ip_hash,
            ua_hash=ua_hash,
        )
        index = USER_INDEX_KEY.format(staff_user_id)
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.set(SESSION_KEY.format(record.key_hash), record.to_json(), ex=self.idle_ttl)
            pipe.sadd(index, record.key_hash)
            pipe.expire(index, self.absolute_ttl)
            await pipe.execute()
        await self._prune_index(staff_user_id)
        return sid, record

    async def resolve(self, sid: str) -> StaffSessionRecord | None:
        """Живая сессия по sid из cookie (с продлением idle TTL) или None."""
        key_hash = session_key_hash(sid)
        if key_hash is None:
            return None
        key = SESSION_KEY.format(key_hash)
        async with self.client.pipeline(transaction=False) as pipe:
            pipe.get(key)
            pipe.ttl(key)
            raw, ttl = await pipe.execute()
        if raw is None:
            return None

        try:
            record = StaffSessionRecord.from_json(key_hash, raw)
        except (ValueError, KeyError, TypeError):
            await self.client.delete(key)
            return None

        remaining = (record.absolute_expires_at - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            await self.revoke(record)
            return None

        # Продлеваем idle TTL, но не чаще раза в touch_interval и не дальше absolute.
        target = min(self.idle_ttl, int(remaining))
        if ttl < 0 or target - ttl >= self.touch_interval:
            await self.client.expire(key, target)   # на удалённом ключе — no-op
        return record

    async def revoke(self, record: StaffSessionRecord) -> None:
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.delete(SESSION_KEY.format(record.key_hash))
            pipe.srem(USER_INDEX_KEY.format(record.staff_user_id), record.key_hash)
            await pipe.execute()

    async def revoke_sid(self, sid: str) -> None:
        """Отзыв по сырому sid (старая cookie при повторном логине)."""
        key_hash = session_key_hash(sid)
        if key_hash is None:
            return
        raw = await self.client.get(SESSION_KEY.format(key_hash))
        if raw is None:
            return
        try:
            await self.revoke(StaffSessionRecord.from_json(key_hash, raw))
        except (ValueError, KeyError, TypeError):
            await self.client.delete(SESSION_KEY.format(key_hash))

    async def revoke_all(self, staff_user_id: UUID, *, except_key_hash: str | None = None) -> int:
        """Отозвать все сессии пользователя (кроме except_key_hash). Возвращает число живых."""
        index = USER_INDEX_KEY.format(staff_user_id)
        victims = [m for m in await self.client.smembers(index) if m != except_key_hash]
        if not victims:
            return 0
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.delete(*(SESSION_KEY.format(m) for m in victims))
            pipe.srem(index, *victims)
            deleted, _ = await pipe.execute()
        return int(deleted)

    async def _prune_index(self, staff_user_id: UUID) -> None:
        """Убрать из индекса sid'ы, чьи ключи уже истекли по TTL."""
        index = USER_INDEX_KEY.format(staff_user_id)
        members = list(await self.client.smembers(index))
        if not members:
            return
        async with self.client.pipeline(transaction=False) as pipe:
            for member in members:
                pipe.exists(SESSION_KEY.format(member))
            alive = await pipe.execute()
        dead = [m for m, exists in zip(members, alive, strict=True) if not exists]
        if dead:
            await self.client.srem(index, *dead)


session_store = StaffSessionStore(
    redis,
    idle_ttl=settings.session_idle_ttl_seconds,
    absolute_ttl=settings.session_absolute_ttl_seconds,
    touch_interval=settings.session_touch_interval_seconds,
)


def get_session_store() -> StaffSessionStore:
    return session_store

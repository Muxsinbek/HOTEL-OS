"""Защита входа от перебора, которая не запирает ресепшен в 3 часа ночи.

1. Задержка по паре (аккаунт, IP): 0 / 1 / 2 / 4 / 8 с перед проверкой пароля — по числу
   неудач подряд с этого IP; потолок 8 с, сброс после успешного входа или через 15 минут
   без неудач. Человеку с опечаткой в раскладке это почти незаметно, автоматике — дорого.
   Параллельный обход задержки упирается в rate limit (5/мин на пару, 10/мин на IP).
2. Блокировка аккаунта — только при распределённой атаке: ≥ 20 неудач за час с ≥ 3 IP.
   Это уже не опечатки, а перебор. Снимается сама (15 мин) или hotel_admin'ом.
3. hotel_admin дополнительно блокируется по старому правилу (5 неудач подряд → 15 мин) —
   счётчик в БД, см. service.py. Снаружи такая блокировка неотличима от обычной неудачи:
   та же задержка, та же проверка argon2, тот же invalid_credentials.

«Аккаунт» здесь — пара (slug отеля, email), независимо от того, есть ли такой сотрудник:
задержки и распределённая блокировка одинаковы для существующих и несуществующих email,
иначе они выдавали бы, какие аккаунты есть в системе.

Ключи содержат hash tag {account}: Lua-скрипт трогает два ключа, в Redis Cluster
они обязаны лежать в одном слоте.
"""

import secrets

from app.core.config import settings
from app.core.security import keyed_hash
from app.db.redis import redis

DELAY_KEY = "login_delay:{{{account}}}:{ip}"      # (аккаунт, IP) → неудач подряд
FAILURES_KEY = "login_failures:{{{account}}}"     # аккаунт → ZSET неудач за окно
ATTACK_LOCK_KEY = "login_lock:{{{account}}}"      # блокировка при распределённой атаке

# Сколько последних неудач хранить на аккаунт: память ограничена даже под ботнетом.
_WINDOW_CAP = 1000

_RECORD_FAILURE = redis.register_script(f"""
-- KEYS[1] окно неудач аккаунта (ZSET), KEYS[2] счётчик задержки пары (аккаунт, IP)
-- ARGV: ip_hash, window_ms, min_failures, min_ips, delay_reset_s, nonce
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local window = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
redis.call('ZADD', KEYS[1], now, ARGV[1] .. ':' .. now .. ':' .. ARGV[6])
redis.call('ZREMRANGEBYRANK', KEYS[1], 0, -{_WINDOW_CAP + 1})
redis.call('PEXPIRE', KEYS[1], window)
redis.call('INCR', KEYS[2])
redis.call('EXPIRE', KEYS[2], tonumber(ARGV[5]))

local members = redis.call('ZRANGE', KEYS[1], 0, -1)
if #members < tonumber(ARGV[3]) then return 0 end
local seen, distinct = {{}}, 0
for _, member in ipairs(members) do
    local ip = string.match(member, '^([^:]+):')
    if not seen[ip] then
        seen[ip] = true
        distinct = distinct + 1
    end
end
if distinct >= tonumber(ARGV[4]) then return 1 end
return 0
""")


def account_key(hotel_slug: str, email: str) -> str:
    return keyed_hash(f"{hotel_slug}\n{email}", purpose="login_account")


def delay_for(consecutive_failures: int) -> int:
    """0 → 0 с, 1 → 1, 2 → 2, 3 → 4, 4+ → 8 (потолок)."""
    if consecutive_failures <= 0:
        return 0
    return min(2 ** (consecutive_failures - 1), settings.login_delay_cap_seconds)


async def pending_delay(account: str, ip_hash: str) -> int:
    failures = await redis.get(DELAY_KEY.format(account=account, ip=ip_hash))
    return delay_for(int(failures or 0))


async def record_failure(account: str, ip_hash: str) -> bool:
    """Учесть неудачу. True — картина распределённой атаки, аккаунт надо блокировать."""
    attack = await _RECORD_FAILURE(
        keys=[FAILURES_KEY.format(account=account), DELAY_KEY.format(account=account, ip=ip_hash)],
        args=[
            ip_hash,
            settings.login_attack_window_seconds * 1000,
            settings.login_attack_min_failures,
            settings.login_attack_min_ips,
            settings.login_delay_reset_seconds,
            secrets.token_hex(4),
        ],
    )
    return bool(attack)


async def reset_delay(account: str, ip_hash: str) -> None:
    await redis.delete(DELAY_KEY.format(account=account, ip=ip_hash))


async def attack_lock_left(account: str) -> int:
    """Сколько секунд ещё действует блокировка по распределённой атаке (0 — нет).

    Одна метка для любого аккаунта — существующего или нет: поэтому ответы совпадают.
    """
    ttl = await redis.ttl(ATTACK_LOCK_KEY.format(account=account))
    return max(ttl, 0)


async def set_attack_lock(account: str) -> None:
    await redis.set(
        ATTACK_LOCK_KEY.format(account=account), "1", ex=settings.login_lock_seconds
    )


async def clear(account: str) -> None:
    """Снять всё состояние защиты аккаунта (разблокировка hotel_admin'ом)."""
    keys = [FAILURES_KEY.format(account=account), ATTACK_LOCK_KEY.format(account=account)]
    keys += [key async for key in redis.scan_iter(match=DELAY_KEY.format(account=account, ip="*"))]
    await redis.delete(*keys)

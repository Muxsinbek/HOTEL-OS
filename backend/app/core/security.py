import asyncio
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import settings

# 128 бит энтропии → 22 символа base64url. Годится в URL и в QR.
OPAQUE_TOKEN_BYTES = 16
# 256 бит → 43 символа base64url. Идентификатор сессии персонала.
SESSION_ID_BYTES = 32


def generate_opaque_token() -> str:
    return secrets.token_urlsafe(OPAQUE_TOKEN_BYTES)


def hash_opaque_token(token: str) -> bytes:
    """sha256 от токена. В БД хранится только хеш: утечка дампа не даёт рабочих QR/сессий.

    Соль не нужна: токен случайный (128 бит), перебор по словарю невозможен.
    """
    return hashlib.sha256(token.encode("ascii")).digest()


def generate_session_id() -> str:
    return secrets.token_urlsafe(SESSION_ID_BYTES)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def keyed_hash(value: str, *, purpose: str) -> str:
    """HMAC-SHA256(SECRET_KEY, purpose ‖ value), hex.

    Для псевдонимизации IP/UA/email. Голый sha256 здесь не годится: всё
    пространство IPv4 (2^32) перебирается за минуты, и «хеш IP» = сам IP.
    purpose разводит домены: хеш email для аудита ≠ ключу rate limit.
    """
    message = f"{purpose}\x00{value}".encode()
    return hmac.new(settings.secret_key.get_secret_value().encode(), message, "sha256").hexdigest()


# ── Пароли (argon2id) ───────────────────────────────────────────

password_hasher = PasswordHasher(
    time_cost=settings.argon2_time_cost,
    memory_cost=settings.argon2_memory_cost_kib,
    parallelism=settings.argon2_parallelism,
    type=Type.ID,
)

# argon2 — CPU + 64 MiB на вызов. Без ограничения волна логинов съест память
# процесса; без to_thread — заблокирует event loop на время хеширования.
_argon2_slots = asyncio.Semaphore(settings.argon2_max_concurrency)
_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return password_hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


async def hash_password_async(password: str) -> str:
    async with _argon2_slots:
        return await asyncio.to_thread(hash_password, password)


async def verify_password_async(password_hash: str, password: str) -> bool:
    async with _argon2_slots:
        return await asyncio.to_thread(verify_password, password_hash, password)


async def verify_dummy_password(password: str) -> None:
    """Та же работа, что и настоящая проверка, — для ветки «нет такого пользователя».

    Без неё ответ на несуществующий email приходит на ~30 мс быстрее
    и выдаёт, какие аккаунты существуют (user enumeration по таймингу).
    """
    await verify_password_async(await _get_dummy_hash(), password)


async def _get_dummy_hash() -> str:
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = await hash_password_async(secrets.token_urlsafe(32))
    return _dummy_hash


async def warm_up_password_hasher() -> None:
    """Вызывается на старте: dummy-хеш готов до первого логина."""
    await _get_dummy_hash()

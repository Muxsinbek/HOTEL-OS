import hashlib
import secrets

from argon2 import PasswordHasher

# 128 бит энтропии → 22 символа base64url. Годится в URL и в QR.
OPAQUE_TOKEN_BYTES = 16

# Параметры argon2-cffi по умолчанию — argon2id (RFC 9106, low-memory profile).
_password_hasher = PasswordHasher()


def generate_opaque_token() -> str:
    return secrets.token_urlsafe(OPAQUE_TOKEN_BYTES)


def hash_opaque_token(token: str) -> bytes:
    """sha256 от токена. В БД хранится только хеш: утечка дампа не даёт рабочих QR/сессий.

    Соль не нужна: токен случайный (128 бит), перебор по словарю невозможен.
    """
    return hashlib.sha256(token.encode("ascii")).digest()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except Exception:  # noqa: BLE001 — любые ошибки argon2 = «не совпало»
        return False

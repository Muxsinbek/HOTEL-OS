"""AES-GCM для значений, которые лежат в Redis, но не должны жить в его дампах.

Redis пишет AOF/RDB, дампы уезжают в бэкапы и реплики и живут там дольше любого TTL.
Поэтому сырые QR-токены задания печати кладутся в Redis не как есть, а шифротекстом:
ключ берётся из env (`PRINT_TOKEN_KEY`), в Redis его нет — дамп сам по себе бесполезен.

Формат: `v1.<nonce>.<ciphertext>` (base64url без padding). AAD привязывает шифротекст
к заданию и номеру: блоб, переставленный в другое задание, не расшифруется.
"""

import hashlib
import os
from base64 import urlsafe_b64decode, urlsafe_b64encode
from functools import lru_cache

import structlog
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings

log = structlog.get_logger(__name__)

VERSION = "v1"
NONCE_BYTES = 12
KEY_BYTES = 32


class DecryptionFailed(Exception):
    """Ключ сменился, значение испорчено или пришло из другого контекста (AAD)."""


def _b64(raw: bytes) -> str:
    return urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


@lru_cache(maxsize=1)
def print_token_key() -> bytes:
    """Ключ шифрования токенов печати: PRINT_TOKEN_KEY или производный от SECRET_KEY.

    Отдельный ключ лучше: его можно ротировать, не выбрасывая сессии персонала.
    Но и производный решает главное — в Redis ключа нет ни в каком виде.
    """
    configured = settings.print_token_key.get_secret_value().strip()
    if configured:
        for decode in (_unb64, bytes.fromhex):
            try:
                key = decode(configured)
            except ValueError:
                continue
            if len(key) == KEY_BYTES:
                return key
        raise ValueError(
            "PRINT_TOKEN_KEY: нужны 32 байта в base64url или hex, например "
            'python -c "import secrets;print(secrets.token_urlsafe(32))"'
        )
    log.warning("crypto.print_token_key_derived_from_secret_key")
    return HKDF(
        algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None,
        info=b"hotelos:print_token_key",
    ).derive(settings.secret_key.get_secret_value().encode())


def seal(plaintext: str, *, aad: str) -> str:
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(print_token_key()).encrypt(nonce, plaintext.encode(), aad.encode())
    return f"{VERSION}.{_b64(nonce)}.{_b64(ciphertext)}"


def unseal(blob: str, *, aad: str) -> str:
    version, _, rest = blob.partition(".")
    nonce_text, _, ciphertext_text = rest.partition(".")
    if version != VERSION or not nonce_text or not ciphertext_text:
        raise DecryptionFailed("unknown format")
    try:
        plaintext = AESGCM(print_token_key()).decrypt(
            _unb64(nonce_text), _unb64(ciphertext_text), aad.encode()
        )
    except (InvalidTag, ValueError) as error:
        raise DecryptionFailed(str(error)) from error
    return plaintext.decode()


def fingerprint() -> str:
    """Короткий отпечаток ключа для логов — понять «сменился ключ» без самого ключа."""
    return hashlib.sha256(print_token_key()).hexdigest()[:12]

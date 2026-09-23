"""Зависимости гостевой сессии.

Порядок на гостевых роутерах (GUEST_GUARD, уровень роутера):
    get_current_guest   cookie → resolve_guest_session (SECURITY DEFINER) → тенант
    guest_csrf_protect  для небезопасных методов
    guest_rate_limit    60/мин на сессию

Сессия гостя живёт в БД, а не в Redis: заявки на неё ссылаются (составной FK),
и «мои заявки» должны переживать перезапуск Redis.
"""

import hmac
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request

from app.core.errors import CsrfFailed, NotAuthenticated
from app.core.rate_limit import RateLimit
from app.core.security import hash_opaque_token, sha256_hex
from app.core.tenancy import TenantContext
from app.db.resolvers import resolve_guest_session
from app.db.session import SessionFactory
from app.modules.auth.cookies import CSRF_HEADER
from app.modules.guests.cookies import (
    GUEST_COOKIES,
    GUEST_CSRF_COOKIE,
    GUEST_SESSION_COOKIE,
    guest_csrf_token,
)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{22,64}$")


@dataclass(frozen=True, slots=True)
class CurrentGuest:
    hotel_id: UUID
    guest_session_id: UUID
    room_id: UUID
    expires_at: datetime
    session_key: str        # sha256(токен), а не сам токен


async def get_current_guest(request: Request) -> CurrentGuest:
    token = request.cookies.get(GUEST_SESSION_COOKIE, "")
    if not _TOKEN_RE.fullmatch(token):
        raise NotAuthenticated("Scan the QR code in your room")
    async with SessionFactory() as session:
        match = await resolve_guest_session(session, hash_opaque_token(token))
    if match is None:
        # Истекла, отозвана (ротация QR, выключение номера) или отель заблокирован.
        raise NotAuthenticated("Scan the QR code in your room", clear_cookies=GUEST_COOKIES)

    guest = CurrentGuest(
        hotel_id=match.hotel_id,
        guest_session_id=match.guest_session_id,
        room_id=match.room_id,
        expires_at=match.expires_at,
        session_key=sha256_hex(token),
    )
    request.state.tenant = TenantContext(match.hotel_id)
    request.state.guest = guest
    return guest


async def guest_csrf_protect(
    request: Request, guest: Annotated[CurrentGuest, Depends(get_current_guest)]
) -> None:
    if request.method in SAFE_METHODS:
        return
    header = request.headers.get(CSRF_HEADER, "").encode()
    cookie = request.cookies.get(GUEST_CSRF_COOKIE, "").encode()
    expected = guest_csrf_token(guest.session_key).encode()
    matches_cookie = hmac.compare_digest(header, cookie)
    matches_session = hmac.compare_digest(header, expected)
    if not header or not (matches_cookie & matches_session):
        raise CsrfFailed()


async def _by_guest_session(request: Request) -> str:
    guest = getattr(request.state, "guest", None)
    if not isinstance(guest, CurrentGuest):
        raise RuntimeError("guest_rate_limit requires get_current_guest to run first")
    return guest.session_key


guest_rate_limit = RateLimit(_by_guest_session, limit=60, window=60, scope="guest")
# Заявки: человек в номере физически не создаёт их пачками.
guest_create_rate_limit = RateLimit(
    _by_guest_session, limit=10, window=10 * 60, scope="guest_create"
)

GUEST_GUARD = [
    Depends(get_current_guest),
    Depends(guest_csrf_protect),
    Depends(guest_rate_limit),
]

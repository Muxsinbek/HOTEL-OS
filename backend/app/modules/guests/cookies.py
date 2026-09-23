"""Cookies гостевой сессии.

hg_session — opaque-токен сессии (HttpOnly), в БД только sha256.
hg_csrf    — не HttpOnly: страница гостя читает его и шлёт в X-CSRF-Token.

Имена отличаются от персонала (hs_session/csrf_token): на планшете ресепшена
обе сессии могут жить в одном браузере одновременно.
"""

from fastapi import Response

from app.core.cookies import session_cookie_params
from app.core.security import keyed_hash

GUEST_SESSION_COOKIE = "hg_session"
GUEST_CSRF_COOKIE = "hg_csrf"
GUEST_COOKIES = (GUEST_SESSION_COOKIE, GUEST_CSRF_COOKIE)


def guest_csrf_token(session_key: str) -> str:
    """HMAC(SECRET_KEY, sha256(токен сессии)) — токен привязан к сессии, как у персонала."""
    return keyed_hash(session_key, purpose="guest_csrf")


def set_guest_cookies(response: Response, *, token: str, session_key: str, max_age: int) -> None:
    params = session_cookie_params(max_age)
    response.set_cookie(GUEST_SESSION_COOKIE, token, httponly=True, **params)
    response.set_cookie(
        GUEST_CSRF_COOKIE, guest_csrf_token(session_key), httponly=False, **params
    )


def clear_guest_cookies(response: Response) -> None:
    for name in GUEST_COOKIES:
        response.delete_cookie(name, **{k: v for k, v in session_cookie_params(0).items()
                                        if k != "max_age"})

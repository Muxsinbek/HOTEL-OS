"""Cookies аутентификации персонала.

hs_session  — сырой sid. HttpOnly: JS страницы его не видит (XSS не уносит сессию).
csrf_token  — НЕ HttpOnly: фронт читает его и шлёт в X-CSRF-Token (double submit).

Оба SameSite=Strict, Path=/, Secure вне local, Max-Age не больше absolute TTL сессии.
"""

from fastapi import Response

from app.core.config import settings
from app.core.security import keyed_hash

SESSION_COOKIE = "hs_session"
CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
AUTH_COOKIES = (SESSION_COOKIE, CSRF_COOKIE)


def csrf_token_for(session_key_hash: str) -> str:
    """CSRF-токен, привязанный к сессии: HMAC(SECRET_KEY, sha256(sid)).

    Signed double submit: наивный double submit (любое совпадение cookie == header)
    обходится подброшенной cookie с соседнего поддомена. Здесь подбросить можно
    только токен собственной сессии атакующего — к сессии жертвы он не подойдёт.
    """
    return keyed_hash(session_key_hash, purpose="csrf")


def _cookie_params(max_age: int) -> dict:
    return {
        "max_age": max_age,
        "path": "/",
        "secure": settings.cookie_secure,
        "samesite": "strict",
    }


def set_session_cookies(response: Response, *, sid: str, csrf_token: str, max_age: int) -> None:
    response.set_cookie(SESSION_COOKIE, sid, httponly=True, **_cookie_params(max_age))
    set_csrf_cookie(response, csrf_token=csrf_token, max_age=max_age)


def set_csrf_cookie(response: Response, *, csrf_token: str, max_age: int) -> None:
    response.set_cookie(CSRF_COOKIE, csrf_token, httponly=False, **_cookie_params(max_age))


def clear_session_cookies(response: Response) -> None:
    for name in AUTH_COOKIES:
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="strict")

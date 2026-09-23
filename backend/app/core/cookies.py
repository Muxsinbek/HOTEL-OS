from app.core.config import settings


def session_cookie_params(max_age: int) -> dict:
    """Общие флаги cookie сессий (персонал и гость): SameSite=Strict, Secure вне local."""
    return {
        "max_age": max_age,
        "path": "/",
        "secure": settings.cookie_secure,
        "samesite": "strict",
    }

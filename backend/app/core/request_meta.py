from fastapi import Request

from app.core.security import keyed_hash

USER_AGENT_MAX_LENGTH = 512


def client_ip(request: Request) -> str:
    """IP клиента. За reverse proxy uvicorn подставляет его из X-Forwarded-For —
    только если прокси в FORWARDED_ALLOW_IPS (иначе заголовок подделывается)."""
    return request.client.host if request.client else "unknown"


def user_agent(request: Request) -> str:
    return request.headers.get("user-agent", "")[:USER_AGENT_MAX_LENGTH]


def ip_hash(request: Request) -> str:
    return keyed_hash(client_ip(request), purpose="ip")


def ua_hash(request: Request) -> str:
    return keyed_hash(user_agent(request), purpose="ua")

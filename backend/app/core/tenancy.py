from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, Request, status


@dataclass(frozen=True, slots=True)
class TenantContext:
    """Кто текущий тенант. Единственный источник hotel_id для доступа к данным.

    Специально отдельный тип, а не голый UUID: его нельзя случайно собрать из
    параметра запроса — только из аутентифицированной сессии (персонал/гость).
    """

    hotel_id: UUID


async def get_current_tenant(request: Request) -> TenantContext:
    """FastAPI-зависимость: тенант текущего запроса.

    Устанавливается аутентификацией (Phase 3 — сессия персонала, Phase 4 — сессия гостя)
    в request.state.tenant. Нет тенанта — нет доступа к тенант-данным (fail closed).
    """
    tenant = getattr(request.state, "tenant", None)
    if not isinstance(tenant, TenantContext):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Tenant is not established")
    return tenant

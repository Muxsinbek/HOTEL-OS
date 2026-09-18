"""Реестр всех моделей: импорт регистрирует таблицы в Base.metadata.

Нужен Alembic (autogenerate) и тестам. Новая модель → добавить импорт сюда.
"""

from app.db.base import Base
from app.modules.audit.models import AuditLog
from app.modules.catalog.models import HotelService, ServiceType
from app.modules.guests.models import GuestSession
from app.modules.hotels.models import Hotel
from app.modules.requests.models import Request, RequestEvent
from app.modules.rooms.models import Room, RoomToken
from app.modules.staff.models import StaffUser
from app.modules.telegram.models import TelegramChat

# Тенант-модели: у всех RLS tenant_isolation. Тест изоляции проходит по этому списку
# и дополнительно сверяет его с pg_catalog (ни одна тенант-таблица не забыта).
TENANT_MODELS: tuple[type[Base], ...] = (
    Hotel,
    StaffUser,
    Room,
    RoomToken,
    GuestSession,
    HotelService,
    Request,
    RequestEvent,
    TelegramChat,
    AuditLog,
)

GLOBAL_MODELS: tuple[type[Base], ...] = (ServiceType,)

__all__ = [
    "GLOBAL_MODELS",
    "TENANT_MODELS",
    "AuditLog",
    "Base",
    "GuestSession",
    "Hotel",
    "HotelService",
    "Request",
    "RequestEvent",
    "Room",
    "RoomToken",
    "ServiceType",
    "StaffUser",
    "TelegramChat",
]

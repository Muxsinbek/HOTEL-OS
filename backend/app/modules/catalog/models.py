import uuid
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin


class ServiceType(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Глобальный справочник типов услуг. НЕ тенант-таблица: без hotel_id и без RLS.

    Приложению выдан только SELECT; пополняется seed'ом/админ-скриптом.
    Новая услуга = новая строка, не миграция.
    """

    __tablename__ = "service_types"

    code: Mapped[str] = mapped_column(String(32), unique=True)    # taxi, transfer, ...
    title: Mapped[dict[str, Any]]                                  # {"en": .., "ru": .., "uz": ..}
    description: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=text("'{}'::jsonb")
    )
    icon: Mapped[str | None] = mapped_column(String(32))
    # JSON Schema (draft 2020-12) для requests.payload + UI-подсказки в x-* ключах.
    form_schema: Mapped[dict[str, Any]]
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")

    __table_args__ = (
        CheckConstraint("code ~ '^[a-z][a-z0-9_]{1,31}$'", name="code_format"),
        CheckConstraint("jsonb_typeof(title) = 'object'", name="title_is_object"),
        CheckConstraint("jsonb_typeof(description) = 'object'", name="description_is_object"),
        CheckConstraint("jsonb_typeof(form_schema) = 'object'", name="form_schema_is_object"),
    )


class HotelService(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Какие услуги из справочника включены у отеля и с какими настройками."""

    __tablename__ = "hotel_services"

    service_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_types.id"))
    is_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    sort_order: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    # Переопределения на уровне отеля: название, часы работы, подсказка гостю.
    settings: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (
        UniqueConstraint("hotel_id", "service_type_id"),
        CheckConstraint("jsonb_typeof(settings) = 'object'", name="settings_is_object"),
    )

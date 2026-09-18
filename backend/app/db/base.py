import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, MetaData, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.ids import uuid7

# Детерминированные имена ограничений: миграции и модели совпадают байт-в-байт,
# а downgrade может ссылаться на ограничения по имени.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

SUPPORTED_LOCALES = ("en", "ru", "uz")
LOCALES_SQL = ", ".join(f"'{loc}'" for loc in SUPPORTED_LOCALES)


def pg_enum(enum_cls: type[StrEnum], name: str) -> Enum:
    """Нативный PostgreSQL ENUM, хранящий значения ('in_progress'), а не имена членов."""
    return Enum(
        enum_cls,
        name=name,
        values_callable=lambda members: [m.value for m in members],
        validate_strings=True,
    )


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        uuid.UUID: Uuid(as_uuid=True),
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
    }
    # Серверные значения (created_at, updated_at, ...) забираются через RETURNING
    # и при INSERT, и при UPDATE. Иначе обращение к ним после flush — lazy load,
    # а в async это MissingGreenlet.
    __mapper_args__ = {"eager_defaults": True}


class UUIDPrimaryKeyMixin:
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid7, sort_order=-20)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), sort_order=90)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), sort_order=91
    )


class TenantMixin:
    """Тенант-таблица: hotel_id NOT NULL + FK на hotels. RLS включается миграцией.

    Удаление отеля каскадно удаляет все его данные (офбординг). Внутри тенанта
    ссылки — NO ACTION: историю не удаляем, а деактивируем/отзываем.
    """

    hotel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("hotels.id", ondelete="CASCADE"), sort_order=-10
    )

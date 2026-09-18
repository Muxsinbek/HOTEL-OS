import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Room(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "rooms"

    number: Mapped[str] = mapped_column(String(16))       # "305", "A-12"
    floor: Mapped[int | None] = mapped_column(SmallInteger)
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())

    __table_args__ = (
        UniqueConstraint("hotel_id", "id"),
        UniqueConstraint("hotel_id", "number"),
        CheckConstraint("length(number) > 0", name="number_not_empty"),
    )


class RoomToken(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """QR-токен номера. В БД — только sha256(token); сам токен существует лишь в QR.

    Ротация = revoked_at у старого + новая строка в одной транзакции.
    Инвариант «не больше одного активного токена на номер» держит частичный
    уникальный индекс.
    """

    __tablename__ = "room_tokens"

    room_id: Mapped[uuid.UUID]
    # Глобально уникален: по нему ищем номер ДО того, как известен отель
    # (см. resolve_room_token в миграции RLS).
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[datetime | None]

    __table_args__ = (
        ForeignKeyConstraint(["hotel_id", "room_id"], ["rooms.hotel_id", "rooms.id"]),
        UniqueConstraint("hotel_id", "id"),
        Index("ix_room_tokens_hotel_id_room_id", "hotel_id", "room_id"),
        Index(
            "uq_room_tokens_one_active_per_room",
            "hotel_id",
            "room_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash_sha256"),
    )

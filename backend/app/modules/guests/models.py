import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import LOCALES_SQL, Base, TenantMixin, UUIDPrimaryKeyMixin

GUEST_SESSION_TTL_HOURS = 24


class GuestSession(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Сессия гостя без регистрации: появляется после скана QR, живёт 24 часа.

    Cookie гостя несёт opaque-токен; в БД — только sha256 от него.
    room_token_id позволяет отозвать все сессии, выданные по скомпрометированному QR.
    """

    __tablename__ = "guest_sessions"

    room_id: Mapped[uuid.UUID]
    room_token_id: Mapped[uuid.UUID]
    session_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    locale: Mapped[str | None] = mapped_column(String(2))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]

    __table_args__ = (
        ForeignKeyConstraint(["hotel_id", "room_id"], ["rooms.hotel_id", "rooms.id"]),
        ForeignKeyConstraint(
            ["hotel_id", "room_token_id"], ["room_tokens.hotel_id", "room_tokens.id"]
        ),
        UniqueConstraint("hotel_id", "id"),
        Index("ix_guest_sessions_hotel_id_room_id", "hotel_id", "room_id"),
        Index("ix_guest_sessions_hotel_id_room_token_id", "hotel_id", "room_token_id"),
        CheckConstraint("octet_length(session_hash) = 32", name="session_hash_sha256"),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        CheckConstraint(f"locale IS NULL OR locale IN ({LOCALES_SQL})", name="locale"),
    )

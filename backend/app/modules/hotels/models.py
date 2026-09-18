from typing import Any

from sqlalchemy import CheckConstraint, String, text, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import LOCALES_SQL, Base, TimestampMixin, UUIDPrimaryKeyMixin


class Hotel(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Тенант. RLS: отель видит только собственную строку (id = app.hotel_id)."""

    __tablename__ = "hotels"

    slug: Mapped[str] = mapped_column(String(63), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    timezone: Mapped[str] = mapped_column(
        String(64), default="Asia/Tashkent", server_default="Asia/Tashkent"
    )
    default_locale: Mapped[str] = mapped_column(String(2), default="ru", server_default="ru")
    settings: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=text("'{}'::jsonb")
    )
    # Счётчик человекочитаемых номеров заявок («Заявка #42») — свой у каждого отеля.
    last_request_number: Mapped[int] = mapped_column(default=0, server_default="0")

    __table_args__ = (
        CheckConstraint(r"slug ~ '^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$'", name="slug_format"),
        CheckConstraint(f"default_locale IN ({LOCALES_SQL})", name="default_locale"),
        CheckConstraint("jsonb_typeof(settings) = 'object'", name="settings_is_object"),
        CheckConstraint("last_request_number >= 0", name="last_request_number_non_negative"),
    )

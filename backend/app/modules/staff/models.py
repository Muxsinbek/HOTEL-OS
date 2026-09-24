from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    SmallInteger,
    String,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    LOCALES_SQL,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    pg_enum,
)


class StaffRole(StrEnum):
    HOTEL_ADMIN = "hotel_admin"
    RECEPTION = "reception"


STAFF_ROLE = pg_enum(StaffRole, "staff_role")


class StaffUser(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    __tablename__ = "staff_users"

    # Email уникален в пределах отеля, не глобально: один человек может работать
    # в двух отелях сети. Логин поэтому требует идентификации отеля (slug) — Phase 3.
    email: Mapped[str] = mapped_column(String(254))
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[StaffRole] = mapped_column(STAFF_ROLE)
    password_hash: Mapped[str] = mapped_column(String(255))   # argon2id
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    locale: Mapped[str] = mapped_column(String(2), default="ru", server_default="ru")
    last_login_at: Mapped[datetime | None]
    # Неудачные входы подряд (сброс при успехе). locked_until ставится hotel_admin'у
    # после N неудач подряд и любому — при распределённой атаке (auth/throttle.py).
    failed_attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    locked_until: Mapped[datetime | None]
    # Пароль выдан администратором (создание/сброс) → до смены сессия пускает только в
    # /auth/*. Снимается исключительно успешной сменой пароля самим сотрудником.
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=false())
    # Telegram-аккаунт сотрудника (команда /me КОД в группе отеля): по нему кнопка
    # «Принял» в группе подписывается именем, а не «отелем». Уникален в пределах отеля —
    # один человек может работать в двух отелях сети.
    telegram_user_id: Mapped[int | None] = mapped_column(BigInteger)

    __table_args__ = (
        UniqueConstraint("hotel_id", "id"),          # цель составных FK
        UniqueConstraint("hotel_id", "email"),
        UniqueConstraint("hotel_id", "telegram_user_id"),
        CheckConstraint(
            "email = lower(email) AND position('@' IN email) > 1", name="email_normalized"
        ),
        CheckConstraint(f"locale IN ({LOCALES_SQL})", name="locale"),
        CheckConstraint("failed_attempts >= 0", name="failed_attempts_non_negative"),
    )

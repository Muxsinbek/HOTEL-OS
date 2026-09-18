from sqlalchemy import BigInteger, CheckConstraint, Index, String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import LOCALES_SQL, Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin


class TelegramChat(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Telegram-группа ресепшена, куда бот шлёт заявки отеля."""

    __tablename__ = "telegram_chats"

    # Глобально уникален: по chat_id из апдейта бот определяет отель
    # (resolve_telegram_chat). Одна группа — один отель.
    chat_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    title: Mapped[str | None] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    locale: Mapped[str] = mapped_column(String(2), default="ru", server_default="ru")

    __table_args__ = (
        Index("ix_telegram_chats_hotel_id", "hotel_id"),
        CheckConstraint(f"locale IN ({LOCALES_SQL})", name="locale"),
    )

"""Поиск тенанта ДО того, как он известен: скан QR, cookie гостя, логин, апдейт Telegram.

Проблема: все тенант-таблицы под RLS, а в этих точках входа app.hotel_id ещё нет —
обычный SELECT вернёт пусто. Решение — узкие SECURITY DEFINER функции
(миграция 0002), которые по секрету/ключу возвращают ровно одну привязку и ничего
больше. Выгрузить через них таблицу нельзя: на вход нужен точный хеш/ключ.

Вызываются из сессии без тенанта (SessionFactory); дальше код открывает
tenant_session(TenantContext(hotel_id)).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class RoomTokenMatch:
    hotel_id: UUID
    room_id: UUID
    room_token_id: UUID


@dataclass(frozen=True, slots=True)
class GuestSessionMatch:
    hotel_id: UUID
    guest_session_id: UUID
    room_id: UUID
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class TelegramChatMatch:
    hotel_id: UUID
    telegram_chat_id: UUID


async def resolve_room_token(session: AsyncSession, token_hash: bytes) -> RoomTokenMatch | None:
    """Активный токен активного номера активного отеля."""
    row = (
        await session.execute(
            text("SELECT hotel_id, room_id, room_token_id FROM resolve_room_token(:h)"),
            {"h": token_hash},
        )
    ).one_or_none()
    return RoomTokenMatch(*row) if row else None


async def resolve_guest_session(
    session: AsyncSession, session_hash: bytes
) -> GuestSessionMatch | None:
    """Не отозванная и не истёкшая сессия гостя активного отеля."""
    row = (
        await session.execute(
            text(
                "SELECT hotel_id, guest_session_id, room_id, expires_at "
                "FROM resolve_guest_session(:h)"
            ),
            {"h": session_hash},
        )
    ).one_or_none()
    return GuestSessionMatch(*row) if row else None


async def resolve_hotel_by_slug(session: AsyncSession, slug: str) -> UUID | None:
    """slug → id активного отеля (для логина персонала: /{slug}/login)."""
    return (
        await session.execute(text("SELECT resolve_hotel_by_slug(:slug)"), {"slug": slug})
    ).scalar_one()


async def resolve_telegram_chat(session: AsyncSession, chat_id: int) -> TelegramChatMatch | None:
    """chat_id группы → отель (для апдейтов бота: кнопки «Принять»/«Готово»)."""
    row = (
        await session.execute(
            text("SELECT hotel_id, telegram_chat_id FROM resolve_telegram_chat(:c)"),
            {"c": chat_id},
        )
    ).one_or_none()
    return TelegramChatMatch(*row) if row else None

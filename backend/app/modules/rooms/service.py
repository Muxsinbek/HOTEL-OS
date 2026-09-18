"""Номера и их QR-токены.

Главное ограничение: в БД хранится только sha256(token), поэтому напечатать QR можно
лишь в момент выпуска токена. «Перепечатать табличку» = ротация (старый QR перестаёт
работать для новых сканов). Это осознанная цена того, что дамп БД не даёт рабочих QR.
"""

import re
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AppError
from app.core.security import generate_opaque_token, hash_opaque_token
from app.modules.guests.models import GuestSession
from app.modules.rooms.models import Room, RoomToken

MAX_BULK_ROOMS = 500

# Номер: латиница, цифры, пробел, точка, слеш, дефис; начинается и кончается буквой/цифрой.
ROOM_NUMBER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9 ./-]{0,14}[A-Za-z0-9])?$")
# Диапазон: «101-120», «101–120», «A1-A12», «A01-A12». Префикс справа можно не повторять.
_RANGE_RE = re.compile(
    r"^(?P<prefix>[A-Za-z]*)(?P<start>\d+)\s*[-–—]\s*(?P=prefix)?(?P<end>\d+)$"
)
_SEPARATORS = re.compile(r"[,;\n]+")


class InvalidRoomNumbers(AppError):
    status_code = 422
    code = "invalid_room_numbers"
    message = "Room numbers could not be parsed"


def parse_room_numbers(spec: str, *, limit: int = MAX_BULK_ROOMS) -> list[str]:
    """«101-120, 201-205, A1-A3, 301» → ['101', …, '120', '201', …, 'A3', '301'].

    Порядок сохраняется, повторы убираются. Ведущие нули диапазона сохраняются
    (A01-A12 → A01…A12). Номер с дефисом между цифрами (10-2) — это диапазон;
    такие номера заводятся по одному.
    """
    numbers: list[str] = []
    seen: set[str] = set()
    for raw in _SEPARATORS.split(spec):
        item = " ".join(raw.split())
        if not item:
            continue
        if match := _RANGE_RE.fullmatch(item):
            start_text, end_text = match["start"], match["end"]
            start, end = int(start_text), int(end_text)
            if start > end:
                raise InvalidRoomNumbers(details={"item": item, "reason": "range_reversed"})
            if end - start + 1 > limit:
                raise InvalidRoomNumbers(details={"item": item, "reason": "too_many"})
            width = len(start_text) if start_text.startswith("0") and len(start_text) > 1 else 0
            candidates = [f"{match['prefix']}{n:0{width}d}" for n in range(start, end + 1)]
        elif ROOM_NUMBER_RE.fullmatch(item):
            candidates = [item]
        else:
            raise InvalidRoomNumbers(details={"item": item, "reason": "invalid"})

        for number in candidates:
            if len(number) > 16 or not ROOM_NUMBER_RE.fullmatch(number):
                raise InvalidRoomNumbers(details={"item": item, "reason": "invalid"})
            if number not in seen:
                seen.add(number)
                numbers.append(number)
        if len(numbers) > limit:
            raise InvalidRoomNumbers(details={"item": item, "reason": "too_many"})

    if not numbers:
        raise InvalidRoomNumbers(details={"item": "", "reason": "empty"})
    return numbers


def derive_floor(number: str) -> int | None:
    """Этаж из номера по гостиничной традиции: 305 → 3, 1204 → 12. Иначе None."""
    if number.isdigit() and len(number) >= 3:
        return int(number[:-2])
    return None


async def create_rooms(
    session: AsyncSession, *, hotel_id: UUID, numbers: Sequence[str], floor: int | None
) -> tuple[list[Room], list[str]]:
    """Создать отсутствующие номера. Возвращает (созданные, пропущенные как существующие)."""
    existing = set(
        (await session.execute(select(Room.number).where(Room.number.in_(numbers)))).scalars()
    )
    created = [
        Room(
            hotel_id=hotel_id,
            number=number,
            floor=floor if floor is not None else derive_floor(number),
        )
        for number in numbers
        if number not in existing
    ]
    session.add_all(created)
    await session.flush()
    return created, [n for n in numbers if n in existing]


def qr_url(token: str) -> str:
    return f"{settings.guest_app_url.rstrip('/')}/g/{token}"


async def revoke_active_token(session: AsyncSession, room_id: UUID) -> UUID | None:
    """Отозвать активный токен номера (если есть). Возвращает его id."""
    return (
        await session.execute(
            update(RoomToken)
            .where(RoomToken.room_id == room_id, RoomToken.revoked_at.is_(None))
            .values(revoked_at=func.now())
            .returning(RoomToken.id)
            .execution_options(synchronize_session=False)
        )
    ).scalar_one_or_none()


async def issue_token(session: AsyncSession, room: Room) -> tuple[str, RoomToken]:
    """Выпустить новый токен номера (старый, если был, отзывается). Сырой токен —
    единственный раз здесь: вернуть в QR/ответ и забыть."""
    await revoke_active_token(session, room.id)
    plain = generate_opaque_token()
    token = RoomToken(hotel_id=room.hotel_id, room_id=room.id, token_hash=hash_opaque_token(plain))
    session.add(token)
    await session.flush()
    return plain, token


async def revoke_guest_sessions(
    session: AsyncSession, *, room_id: UUID | None = None, room_token_id: UUID | None = None
) -> int:
    """Отозвать живые гостевые сессии номера или выданные по конкретному QR."""
    if (room_id is None) == (room_token_id is None):
        raise ValueError("нужен ровно один из room_id / room_token_id")
    condition = (
        GuestSession.room_id == room_id
        if room_id is not None
        else GuestSession.room_token_id == room_token_id
    )
    result = await session.execute(
        update(GuestSession)
        .where(condition, GuestSession.revoked_at.is_(None), GuestSession.expires_at > func.now())
        .values(revoked_at=func.now())
        .execution_options(synchronize_session=False)
    )
    return result.rowcount

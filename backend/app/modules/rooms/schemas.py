from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.rooms.service import MAX_BULK_ROOMS, ROOM_NUMBER_RE

Floor = Annotated[int, Field(ge=-5, le=200)]


def _room_number(value: str) -> str:
    value = " ".join(value.split())
    if not ROOM_NUMBER_RE.fullmatch(value):
        raise ValueError("room number: 1–16 chars, latin letters, digits, space . / -")
    return value


class RoomOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    number: str
    floor: int | None
    is_active: bool


class AdminRoomOut(RoomOut):
    qr_issued_at: datetime | None = None   # активный QR выпущен тогда; None — QR нет


class RoomCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: str
    floor: Floor | None = None     # не задан — выводится из номера (305 → 3)

    _check_number = field_validator("number")(_room_number)


class RoomUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: str | None = None
    floor: Floor | None = None     # явный null — убрать этаж
    is_active: bool | None = None

    @field_validator("number")
    @classmethod
    def _check_number(cls, value: str | None) -> str | None:
        return None if value is None else _room_number(value)


class RoomsBulkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # «101-120, 201–220, A1-A5, 301»
    numbers: Annotated[str, Field(min_length=1, max_length=4000)]
    floor: Floor | None = None


class RoomsBulkResult(BaseModel):
    created: list[AdminRoomOut]
    skipped: list[str]             # уже существовали


class IssuedToken(BaseModel):
    room_id: UUID
    room_number: str
    token: str                     # показывается один раз: в БД только sha256
    url: str


class QrPlatesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None — все активные номера.
    room_ids: Annotated[list[UUID], Field(min_length=1, max_length=MAX_BULK_ROOMS)] | None = None
    # False — только номера без активного QR; True — перевыпустить (старые QR перестанут работать).
    rotate: bool = False


class PrintJobOut(BaseModel):
    id: UUID
    created_at: datetime
    expires_at: datetime           # после этого повторная загрузка невозможна
    plates: int
    created_by: UUID


class CheckoutResult(BaseModel):
    room_id: UUID
    room_number: str
    revoked_sessions: int

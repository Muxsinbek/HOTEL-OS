from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.modules.rooms.models import Room

router = APIRouter(prefix="/rooms", tags=["staff: rooms"])


class RoomOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    number: str
    floor: int | None
    is_active: bool


@router.get("", response_model=list[RoomOut])
async def list_rooms(session: Annotated[AsyncSession, Depends(get_session)]) -> list[Room]:
    # Без WHERE hotel_id: тенант уже задан сессией персонала, остальное делает RLS.
    return list((await session.execute(select(Room).order_by(Room.number))).scalars())

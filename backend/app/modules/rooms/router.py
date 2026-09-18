<<<<<<< HEAD
import asyncio
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.db.session import get_session
from app.modules.audit.service import AuditAction, record_staff_action
from app.modules.auth.dependencies import CurrentStaff, get_current_staff
from app.modules.guests.models import GuestSession
from app.modules.hotels.models import Hotel
from app.modules.requests.models import Request as GuestRequest
from app.modules.rooms import service
from app.modules.rooms.models import Room, RoomToken
from app.modules.rooms.plates import Plate, render_plates
from app.modules.rooms.schemas import (
    AdminRoomOut,
    IssuedToken,
    QrPlatesRequest,
    RoomCreate,
    RoomOut,
    RoomsBulkCreate,
    RoomsBulkResult,
    RoomUpdate,
)

DbSession = Annotated[AsyncSession, Depends(get_session)]
Staff = Annotated[CurrentStaff, Depends(get_current_staff)]

# Естественный порядок: этаж, длина номера, номер (101 < 1001, а не наоборот).
ROOM_ORDER = (Room.floor.asc().nulls_last(), func.length(Room.number), Room.number)

# ── /api/v1/staff/rooms — любой сотрудник ───────────────────────
=======
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.modules.rooms.models import Room
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

router = APIRouter(prefix="/rooms", tags=["staff: rooms"])


<<<<<<< HEAD
@router.get("", response_model=list[RoomOut])
async def list_rooms(session: DbSession) -> list[Room]:
    # Без WHERE hotel_id: тенант уже задан сессией персонала, остальное делает RLS.
    return list((await session.execute(select(Room).order_by(*ROOM_ORDER))).scalars())


# ── /api/v1/admin/rooms — hotel_admin ───────────────────────────

admin_router = APIRouter(prefix="/rooms", tags=["admin: rooms"])


def _audit(
    session: AsyncSession, request: Request, staff: CurrentStaff, action: AuditAction,
    room: Room, **data,
) -> None:
    record_staff_action(
        session, request, hotel_id=staff.hotel_id, staff_user_id=staff.staff_user_id,
        action=action, entity_type="room", entity_id=room.id,
        data={"number": room.number, **data},
    )


async def _room_or_404(session: AsyncSession, room_id: UUID) -> Room:
    # Номер чужого отеля для RLS не существует → 404, а не 403.
    room = await session.get(Room, room_id)
    if room is None:
        raise NotFound("Room not found")
    return room


async def _admin_room(session: AsyncSession, room: Room) -> AdminRoomOut:
    issued_at = (
        await session.execute(
            select(RoomToken.created_at).where(
                RoomToken.room_id == room.id, RoomToken.revoked_at.is_(None)
            )
        )
    ).scalar_one_or_none()
    return AdminRoomOut.model_validate(room).model_copy(update={"qr_issued_at": issued_at})


async def _ensure_number_free(session: AsyncSession, number: str, *, except_id: UUID | None = None):
    query = select(Room.id).where(Room.number == number)
    if except_id is not None:
        query = query.where(Room.id != except_id)
    if (await session.execute(query)).first() is not None:
        raise Conflict("Room number already exists", details={"number": number})


@admin_router.get("", response_model=list[AdminRoomOut])
async def admin_list_rooms(session: DbSession) -> list[AdminRoomOut]:
    rows = await session.execute(
        select(Room, RoomToken.created_at)
        .outerjoin(
            RoomToken,
            and_(
                RoomToken.hotel_id == Room.hotel_id,
                RoomToken.room_id == Room.id,
                RoomToken.revoked_at.is_(None),
            ),
        )
        .order_by(*ROOM_ORDER)
    )
    return [
        AdminRoomOut.model_validate(room).model_copy(update={"qr_issued_at": issued_at})
        for room, issued_at in rows.tuples()
    ]


@admin_router.post("", response_model=AdminRoomOut, status_code=status.HTTP_201_CREATED)
async def create_room(
    payload: RoomCreate, request: Request, staff: Staff, session: DbSession
) -> AdminRoomOut:
    await _ensure_number_free(session, payload.number)
    [room], _ = await service.create_rooms(
        session, hotel_id=staff.hotel_id, numbers=[payload.number], floor=payload.floor
    )
    _audit(session, request, staff, AuditAction.ROOM_CREATED, room)
    return AdminRoomOut.model_validate(room)


@admin_router.post("/bulk", response_model=RoomsBulkResult, status_code=status.HTTP_201_CREATED)
async def bulk_create_rooms(
    payload: RoomsBulkCreate, request: Request, staff: Staff, session: DbSession
) -> RoomsBulkResult:
    numbers = service.parse_room_numbers(payload.numbers)
    created, skipped = await service.create_rooms(
        session, hotel_id=staff.hotel_id, numbers=numbers, floor=payload.floor
    )
    for room in created:
        _audit(session, request, staff, AuditAction.ROOM_CREATED, room, bulk=True)
    return RoomsBulkResult(
        created=[AdminRoomOut.model_validate(room) for room in created], skipped=skipped
    )


@admin_router.patch("/{room_id}", response_model=AdminRoomOut)
async def update_room(
    room_id: UUID, payload: RoomUpdate, request: Request, staff: Staff, session: DbSession
) -> AdminRoomOut:
    room = await _room_or_404(session, room_id)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("number") is not None and changes["number"] != room.number:
        await _ensure_number_free(session, changes["number"], except_id=room.id)
    if "number" in changes and changes["number"] is None:
        del changes["number"]
    if "is_active" in changes and changes["is_active"] is None:
        del changes["is_active"]

    revoked_sessions = 0
    if changes.get("is_active") is False and room.is_active:
        # QR неактивного номера и так не резолвится; живые сессии гостей тоже гасим.
        revoked_sessions = await service.revoke_guest_sessions(session, room_id=room.id)
    for field, value in changes.items():
        setattr(room, field, value)
    await session.flush()
    _audit(
        session, request, staff, AuditAction.ROOM_UPDATED, room,
        changes=changes, revoked_sessions=revoked_sessions,
    )
    return await _admin_room(session, room)


@admin_router.delete("/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_room(
    room_id: UUID, request: Request, staff: Staff, session: DbSession
) -> Response:
    room = await _room_or_404(session, room_id)
    has_history = (
        await session.execute(
            select(
                or_(
                    exists().where(GuestSession.room_id == room.id),
                    exists().where(GuestRequest.room_id == room.id),
                )
            )
        )
    ).scalar_one()
    if has_history:
        raise Conflict(
            "Room has guest history; deactivate it instead", details={"number": room.number}
        )
    await session.execute(delete(RoomToken).where(RoomToken.room_id == room.id))
    await session.delete(room)
    _audit(session, request, staff, AuditAction.ROOM_DELETED, room)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.post("/{room_id}/token", response_model=IssuedToken)
async def issue_room_token(
    room_id: UUID, request: Request, staff: Staff, session: DbSession
) -> IssuedToken:
    """Выпустить (или перевыпустить) QR номера. Сырой токен — только в этом ответе."""
    room = await _room_or_404(session, room_id)
    if not room.is_active:
        raise Conflict("Room is inactive")
    rotated = await service.revoke_active_token(session, room.id) is not None
    plain, _ = await service.issue_token(session, room)
    _audit(session, request, staff, AuditAction.ROOM_TOKEN_ISSUED, room, rotated=rotated)
    return IssuedToken(
        room_id=room.id, room_number=room.number, token=plain, url=service.qr_url(plain)
    )


@admin_router.delete("/{room_id}/token", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_room_token(
    room_id: UUID, request: Request, staff: Staff, session: DbSession
) -> Response:
    """Отозвать QR (скомпрометирован): гостевые сессии, выданные по нему, тоже гаснут."""
    room = await _room_or_404(session, room_id)
    token_id = await service.revoke_active_token(session, room.id)
    if token_id is not None:
        sessions = await service.revoke_guest_sessions(session, room_token_id=token_id)
        _audit(
            session, request, staff, AuditAction.ROOM_TOKEN_REVOKED, room,
            revoked_sessions=sessions,
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.post(
    "/qr-plates",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "PDF для печати"}},
)
async def print_qr_plates(
    payload: QrPlatesRequest, request: Request, staff: Staff, session: DbSession
) -> Response:
    """Выпустить QR и отдать PDF с табличками (A4, 4 шт. на лист).

    Напечатать можно только что выпущенный QR: в БД хранится sha256.
    rotate=False печатает номера без активного QR; rotate=True перевыпускает QR
    выбранных номеров — старые таблички перестанут работать.
    """
    query = select(Room).where(Room.is_active.is_(True)).order_by(*ROOM_ORDER)
    if payload.room_ids is not None:
        query = query.where(Room.id.in_(payload.room_ids))
    rooms = list((await session.execute(query)).scalars())
    if payload.room_ids is not None and len(rooms) != len(set(payload.room_ids)):
        raise NotFound("Some rooms not found or inactive")

    with_qr = set(
        (
            await session.execute(
                select(RoomToken.room_id).where(
                    RoomToken.revoked_at.is_(None), RoomToken.room_id.in_([r.id for r in rooms])
                )
            )
        ).scalars()
    )
    targets = rooms if payload.rotate else [r for r in rooms if r.id not in with_qr]
    if not targets:
        raise Conflict(
            "Selected rooms already have QR codes; use rotate=true to reissue them",
            details={"skipped": len(rooms)},
        )

    plates: list[Plate] = []
    for room in targets:
        plain, _ = await service.issue_token(session, room)
        plates.append(Plate(room.number, service.qr_url(plain)))
        _audit(
            session, request, staff, AuditAction.ROOM_TOKEN_ISSUED, room,
            rotated=room.id in with_qr, via="qr_plates",
        )

    hotel = await session.get(Hotel, staff.hotel_id)
    assert hotel is not None
    pdf = await asyncio.to_thread(render_plates, hotel.name, plates)
    filename = f"qr-{hotel.slug}-{datetime.now(UTC):%Y%m%d-%H%M}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Plates-Count": str(len(plates)),
            "X-Skipped-Count": str(len(rooms) - len(targets)),
        },
    )
=======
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
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

import asyncio
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Request, Response, status
from redis.exceptions import RedisError
from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.core.ids import uuid7
from app.core.security import hash_opaque_token
from app.db.session import get_session
from app.modules.audit.service import AuditAction, record_staff_action
from app.modules.auth.dependencies import CurrentStaff, get_current_staff
from app.modules.guests.models import GuestSession
from app.modules.hotels.models import Hotel
from app.modules.requests.models import Request as GuestRequest
from app.modules.rooms import print_jobs, service
from app.modules.rooms.models import Room, RoomToken
from app.modules.rooms.plates import Plate, render_plates
from app.modules.rooms.schemas import (
    AdminRoomOut,
    CheckoutResult,
    IssuedToken,
    PrintJobOut,
    QrPlatesRequest,
    RoomCreate,
    RoomOut,
    RoomsBulkCreate,
    RoomsBulkResult,
    RoomUpdate,
)

log = structlog.get_logger(__name__)

DbSession = Annotated[AsyncSession, Depends(get_session)]
Staff = Annotated[CurrentStaff, Depends(get_current_staff)]

# Естественный порядок: этаж, длина номера, номер (101 < 1001, а не наоборот).
ROOM_ORDER = (Room.floor.asc().nulls_last(), func.length(Room.number), Room.number)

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


# ── /api/v1/staff/rooms — любой сотрудник ───────────────────────

router = APIRouter(prefix="/rooms", tags=["staff: rooms"])


@router.get("", response_model=list[RoomOut])
async def list_rooms(session: DbSession) -> list[Room]:
    # Без WHERE hotel_id: тенант уже задан сессией персонала, остальное делает RLS.
    return list((await session.execute(select(Room).order_by(*ROOM_ORDER))).scalars())


@router.post("/{room_id}/checkout", response_model=CheckoutResult)
async def checkout_room(
    room_id: UUID, request: Request, staff: Staff, session: DbSession
) -> CheckoutResult:
    """Гость выехал: гасим его сессии, QR не трогаем.

    Ротация QR для выезда не годится — таблички наклеены, а выезды каждый день.
    Сессии не отзываются сами при появлении новой: в номере живут вдвоём, и второй
    телефон законный. Только явное действие персонала (в дашборде — кнопка в карточке).
    """
    room = await _room_or_404(session, room_id)
    revoked = await service.revoke_guest_sessions(session, room_id=room.id)
    _audit(session, request, staff, AuditAction.ROOM_CHECKOUT, room, revoked_sessions=revoked)
    log.info(
        "room.checkout",
        hotel_id=str(staff.hotel_id), room_id=str(room.id), revoked_sessions=revoked,
    )
    return CheckoutResult(room_id=room.id, room_number=room.number, revoked_sessions=revoked)



# ── /api/v1/admin/rooms — hotel_admin ───────────────────────────

admin_router = APIRouter(prefix="/rooms", tags=["admin: rooms"])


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
    выбранных номеров — старые таблички перестанут работать. Тот же PDF можно скачать
    ещё раз в течение 24 ч: GET /qr-plates/{X-Print-Job-Id}/pdf.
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

    job_id = uuid7()
    printed: list[print_jobs.PrintedPlate] = []
    for room in targets:
        plain, _ = await service.issue_token(session, room)
        printed.append(print_jobs.PrintedPlate(room.id, room.number, plain))
        _audit(
            session, request, staff, AuditAction.ROOM_TOKEN_ISSUED, room,
            rotated=room.id in with_qr, via="qr_plates", print_job=str(job_id),
        )

    hotel = await session.get(Hotel, staff.hotel_id)
    assert hotel is not None
    pdf = await asyncio.to_thread(render_plates, hotel.name, _plates(printed))
    # Сначала токены в БД, потом наружу — и PDF, и задание для повторной загрузки.
    await session.commit()

    job = print_jobs.new_job(
        job_id=job_id, hotel_id=staff.hotel_id, created_by=staff.staff_user_id, plates=printed
    )
    headers = {
        "Content-Disposition": f'attachment; filename="{_filename(hotel.slug)}"',
        "X-Plates-Count": str(len(printed)),
        "X-Skipped-Count": str(len(rooms) - len(targets)),
    }
    try:
        if await print_jobs.save(job):
            headers["X-Print-Job-Id"] = str(job.id)
            headers["X-Print-Job-Expires-At"] = job.expires_at.isoformat()
    except RedisError:
        # PDF важнее окна перепечатки: отдаём его и без задания.
        log.warning("qr_plates.print_job_not_saved", print_job=str(job.id), exc_info=True)
    return Response(content=pdf, media_type="application/pdf", headers=headers)


def _plates(printed: list[print_jobs.PrintedPlate] | tuple[print_jobs.PrintedPlate, ...]):
    return [Plate(p.room_number, service.qr_url(p.token)) for p in printed]


def _filename(slug: str) -> str:
    return f"qr-{slug}-{datetime.now(UTC):%Y%m%d-%H%M}.pdf"


@admin_router.get("/qr-plates", response_model=list[PrintJobOut])
async def list_print_jobs(staff: Staff) -> list[PrintJobOut]:
    """Задания печати отеля за последние 24 часа (без токенов)."""
    return [
        PrintJobOut(
            id=job.id, created_at=job.created_at, expires_at=job.expires_at,
            plates=len(job.plates), created_by=job.created_by,
        )
        for job in await print_jobs.list_jobs(staff.hotel_id)
    ]


@admin_router.get(
    "/qr-plates/{job_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "PDF задания печати"}},
)
async def redownload_qr_plates(
    job_id: UUID, request: Request, staff: Staff, session: DbSession
) -> Response:
    """Тот же PDF ещё раз, без ротации — в течение 24 ч после печати.

    Номера, чей QR с тех пор перевыпущен или отозван (или номер выключен), выпадают:
    мёртвую табличку печатать незачем.
    """
    job = await print_jobs.load(job_id, hotel_id=staff.hotel_id)
    if job is None:
        raise NotFound("Print job not found or expired (re-download window is 24 hours)")

    hashes = [hash_opaque_token(p.token) for p in job.plates]
    alive = set(
        (
            await session.execute(
                select(RoomToken.token_hash)
                .join(Room, and_(Room.hotel_id == RoomToken.hotel_id, Room.id == RoomToken.room_id))
                .where(
                    RoomToken.token_hash.in_(hashes),
                    RoomToken.revoked_at.is_(None),
                    Room.is_active.is_(True),
                )
            )
        ).scalars()
    )
    plates = [p for p, h in zip(job.plates, hashes, strict=True) if h in alive]
    excluded = len(job.plates) - len(plates)
    if not plates:
        raise Conflict(
            "All QR codes of this print job were reissued or revoked",
            details={"excluded": excluded},
        )

    hotel = await session.get(Hotel, staff.hotel_id)
    assert hotel is not None
    pdf = await asyncio.to_thread(render_plates, hotel.name, _plates(plates))
    record_staff_action(
        session, request, hotel_id=staff.hotel_id, staff_user_id=staff.staff_user_id,
        action=AuditAction.QR_PLATES_REDOWNLOADED, entity_type="print_job", entity_id=job.id,
        data={"plates": len(plates), "excluded": excluded},
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{_filename(hotel.slug)}"',
            "X-Plates-Count": str(len(plates)),
            "X-Excluded-Count": str(excluded),
            "X-Print-Job-Expires-At": job.expires_at.isoformat(),
        },
    )

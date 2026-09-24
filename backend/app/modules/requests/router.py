"""Заявки: гостевая часть (/api/v1/guest/requests) и часть персонала (/api/v1/staff/**)."""

import asyncio
import re
from collections.abc import AsyncIterator
from typing import Annotated, Literal
from uuid import UUID

import structlog
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy import Row, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.sse import HEARTBEAT_SECONDS, MAX_STREAM_SECONDS, PING, frame, stream_response
from app.db.session import get_session
from app.modules.auth.dependencies import CurrentStaff, get_current_staff
from app.modules.guests.dependencies import (
    CurrentGuest,
    get_current_guest,
    guest_create_rate_limit,
)
from app.modules.guests.models import GuestSession
from app.modules.hotels.models import Hotel
from app.modules.requests import events, service
from app.modules.requests.cursor import decode_cursor, encode_cursor
from app.modules.requests.models import ActorType, RequestStatus
from app.modules.requests.schemas import (
    FeedbackIn,
    GuestRequestCreate,
    GuestRequestDetail,
    GuestRequestOut,
    HistoryPage,
    StaffEventOut,
    StaffRequestDetail,
    StaffRequestOut,
    StaffServiceOut,
    StatusChange,
    TransitionRequest,
)
from app.modules.telegram import jobs as telegram_jobs

log = structlog.get_logger(__name__)

DbSession = Annotated[AsyncSession, Depends(get_session)]
Guest = Annotated[CurrentGuest, Depends(get_current_guest)]
Staff = Annotated[CurrentStaff, Depends(get_current_staff)]

_IDEMPOTENCY_KEY_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,64}$")


class IdempotencyKeyRequired(AppError):
    status_code = 400
    code = "idempotency_key_required"
    message = "Idempotency-Key header is required (8–64 chars: letters, digits, -._:)"


def _idempotency_key(value: str | None) -> str:
    if value is None or not _IDEMPOTENCY_KEY_RE.fullmatch(value):
        raise IdempotencyKeyRequired()
    return value


def _publish(
    background: BackgroundTasks, event: str, request, service_code: str
) -> None:
    """Событие в шину и задание боту — фоном, то есть уже после commit сессии запроса.

    Иначе подписчик успеет прочитать БД раньше, чем туда попадёт новый статус, а
    упавший Telegram уронил бы создание заявки.
    """
    background.add_task(
        events.publish,
        request.hotel_id,
        event=event,
        request_id=request.id,
        guest_session_id=request.guest_session_id,
        room_id=request.room_id,
        number=request.number,
        status=request.status,
        service_code=service_code,
    )
    notify = (
        telegram_jobs.notify_created if event == events.CREATED else telegram_jobs.notify_status
    )
    background.add_task(notify, request.hotel_id, request.id)


def _guest_out(row: Row) -> GuestRequestOut:
    request, service_code = row
    return GuestRequestOut(
        id=request.id, number=request.number, service_code=service_code,
        status=request.status, payload=request.payload, locale=request.locale,
        created_at=request.created_at, updated_at=request.updated_at,
        closed_at=request.closed_at,
    )


def _staff_out(row: Row) -> StaffRequestOut:
    request, room_number, service_code, service_title, assignee, feedback = row
    return StaffRequestOut(
        id=request.id, number=request.number, room_number=room_number, room_id=request.room_id,
        service_code=service_code, service_title=service_title, status=request.status,
        payload=request.payload, translation=request.translation, locale=request.locale,
        assigned_staff_id=request.assigned_staff_id, assigned_staff_name=assignee,
        feedback=feedback, created_at=request.created_at,
        updated_at=request.updated_at, closed_at=request.closed_at,
    )


# ── Гость ───────────────────────────────────────────────────────

guest_router = APIRouter(prefix="/requests", tags=["guest: requests"])


@guest_router.post(
    "",
    response_model=GuestRequestOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(guest_create_rate_limit)],
)
async def create_request(
    payload: GuestRequestCreate,
    response: Response,
    background: BackgroundTasks,
    guest: Guest,
    session: DbSession,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> GuestRequestOut:
    """Заявка гостя. Idempotency-Key обязателен: мобильная сеть отваливается, клиент
    повторяет запрос — второй таксист отелю не нужен."""
    key = _idempotency_key(idempotency_key)
    guest_session = await session.get(GuestSession, guest.guest_session_id)
    hotel = (await session.execute(select(Hotel))).scalar_one()
    locale = payload.locale or (guest_session.locale if guest_session else None)

    created = await service.create_request(
        session,
        hotel_id=guest.hotel_id,
        guest_session_id=guest.guest_session_id,
        room_id=guest.room_id,
        service_code=payload.service_code,
        payload=payload.payload,
        locale=locale or hotel.default_locale,
        idempotency_key=key,
    )
    if created.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    else:
        _publish(background, events.CREATED, created.request, payload.service_code)
        log.info(
            "request.created",
            hotel_id=str(guest.hotel_id), request_id=str(created.request.id),
            number=created.request.number, service=payload.service_code,
        )
    return _guest_out((created.request, payload.service_code))


@guest_router.get("", response_model=list[GuestRequestOut])
async def list_my_requests(guest: Guest, session: DbSession) -> list[GuestRequestOut]:
    """Только заявки этой гостевой сессии: заявки прошлого гостя того же номера — не его дело."""
    rows = await service.list_for_guest(session, guest.guest_session_id)
    return [_guest_out(row) for row in rows]


async def _guest_detail(
    session: AsyncSession, request_id: UUID, guest_session_id: UUID
) -> GuestRequestDetail:
    row = await service.get_for_guest(session, request_id, guest_session_id)
    history = await service.status_history(session, request_id)
    return GuestRequestDetail(
        **_guest_out(row).model_dump(),
        history=[StatusChange(status=status_, at=at) for status_, at in history],
        feedback=await service.feedback_of(session, request_id),
    )


@guest_router.get("/{request_id}", response_model=GuestRequestDetail)
async def get_my_request(
    request_id: UUID, guest: Guest, session: DbSession
) -> GuestRequestDetail:
    return await _guest_detail(session, request_id, guest.guest_session_id)


@guest_router.post("/{request_id}/feedback", response_model=GuestRequestDetail)
async def rate_my_request(
    request_id: UUID, payload: FeedbackIn, guest: Guest, session: DbSession
) -> GuestRequestDetail:
    """Оценка закрытой заявки одним нажатием. Переголосовать нельзя — 409."""
    await service.set_feedback(
        session,
        request_id=request_id,
        guest_session_id=guest.guest_session_id,
        rating=payload.rating,
    )
    log.info(
        "request.feedback", hotel_id=str(guest.hotel_id), request_id=str(request_id),
        rating=payload.rating,
    )
    return await _guest_detail(session, request_id, guest.guest_session_id)


@guest_router.post("/{request_id}/cancel", response_model=GuestRequestOut)
async def cancel_my_request(
    request_id: UUID, background: BackgroundTasks, guest: Guest, session: DbSession
) -> GuestRequestOut:
    """Отменить, пока заявку не взяли в работу. Повторная отмена — no-op."""
    request, changed = await service.transition(
        session,
        request_id=request_id,
        target=RequestStatus.CANCELLED,
        actor_type=ActorType.GUEST,
        guest_session_id=guest.guest_session_id,
    )
    row = await service.get_for_guest(session, request.id, guest.guest_session_id)
    if changed:
        _publish(background, events.STATUS_CHANGED, request, row[1])
    return _guest_out(row)


# ── Персонал ────────────────────────────────────────────────────

staff_router = APIRouter(prefix="/requests", tags=["staff: requests"])


RoomFilter = Annotated[str | None, Query(max_length=16)]
ServiceFilter = Annotated[str | None, Query(max_length=32)]


@staff_router.get("", response_model=list[StaffRequestOut])
async def list_requests(
    session: DbSession,
    scope: Annotated[Literal["open", "closed", "closed_today", "all"], Query()] = "open",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    room: RoomFilter = None,
    service_code: ServiceFilter = None,
) -> list[StaffRequestOut]:
    rows = (
        await service.closed_today(session, room=room, service=service_code)
        if scope == "closed_today"
        else await service.list_for_staff(
            session, scope=scope, limit=limit, room=room, service=service_code
        )
    )
    return [_staff_out(row) for row in rows]


@staff_router.get("/history", response_model=HistoryPage)
async def request_history(
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=120)] = None,
    room: RoomFilter = None,
    service_code: ServiceFilter = None,
) -> HistoryPage:
    """История заявок постранично. Курсор непрозрачный — это пара (created_at, id)."""
    rows = await service.history_page(
        session,
        limit=limit + 1,                      # лишняя строка = «есть следующая страница»
        cursor=decode_cursor(cursor),
        room=room,
        service=service_code,
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    last = page[-1][0] if page else None
    return HistoryPage(
        items=[_staff_out(row) for row in page],
        next_cursor=encode_cursor(last.created_at, last.id) if has_more and last else None,
    )


@staff_router.get("/{request_id}", response_model=StaffRequestDetail)
async def get_request(request_id: UUID, session: DbSession) -> StaffRequestDetail:
    row = await service.get_for_staff(session, request_id)
    events = await service.events_for_staff(session, request_id)
    return StaffRequestDetail(
        **_staff_out(row).model_dump(),
        events=[
            StaffEventOut(
                event_type=event.event_type, from_status=event.from_status,
                to_status=event.to_status, actor_type=event.actor_type,
                actor_staff_id=event.actor_staff_id, actor_name=actor_name,
                data=event.data, created_at=event.created_at,
            )
            for event, actor_name in events
        ],
    )


@staff_router.post("/{request_id}/transitions", response_model=StaffRequestOut)
async def change_status(
    request_id: UUID,
    payload: TransitionRequest,
    request: Request,
    background: BackgroundTasks,
    staff: Staff,
    session: DbSession,
) -> StaffRequestOut:
    """Сменить статус заявки. Повтор того же статуса ничего не делает и не пишет событие."""
    updated, changed = await service.transition(
        session,
        request_id=request_id,
        target=payload.to_status,
        actor_type=ActorType.STAFF,
        by_staff_id=staff.staff_user_id,
        comment=payload.comment,
    )
    row = await service.get_for_staff(session, request_id)
    if changed:
        _publish(background, events.STATUS_CHANGED, updated, row[2])
        log.info(
            "request.status_changed",
            hotel_id=str(staff.hotel_id), request_id=str(updated.id),
            to=payload.to_status.value, staff_user_id=str(staff.staff_user_id),
        )
    return _staff_out(row)


# ── Дашборд: живая лента ────────────────────────────────────────

staff_events_router = APIRouter(tags=["staff: events"])


@staff_events_router.get("/events", openapi_extra={"x-streaming": True})
async def staff_events(staff: Staff, session: DbSession) -> StreamingResponse:
    """SSE для дашборда: снимок открытых заявок, дальше события своего отеля.

    Отель берётся из сессии сотрудника и только оттуда: параметр запроса здесь стал бы
    дырой в тенантности размером со всю базу.
    """
    snapshot = [
        _staff_out(row).model_dump(mode="json")
        for row in await service.list_for_staff(session, scope="open", limit=200)
    ]
    hotel_id = staff.hotel_id

    async def stream() -> AsyncIterator[bytes]:
        yield frame("snapshot", {"requests": snapshot})
        deadline = asyncio.get_running_loop().time() + MAX_STREAM_SECONDS
        bus = events.subscribe(hotel_id, idle_timeout=HEARTBEAT_SECONDS)
        try:
            async for payload in bus:
                if asyncio.get_running_loop().time() >= deadline:
                    yield frame("closed", {"reason": "max_age"})
                    return
                if payload is None:
                    yield PING
                else:
                    yield frame(payload["event"], payload)
        finally:
            await bus.aclose()

    return stream_response(stream())


@staff_events_router.get("/services", response_model=list[StaffServiceOut])
async def staff_services(session: DbSession) -> list[StaffServiceOut]:
    """Услуги отеля со схемами форм: дашборд рисует payload по ним человеческим текстом."""
    return [
        StaffServiceOut.model_validate(item) for item in await service.enabled_services(session)
    ]

"""Заявки: создание гостем, смена статуса, выборки для персонала и гостя."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, and_, func, literal, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import AppError, NotFound
from app.modules.catalog.models import HotelService, ServiceType
from app.modules.guests.models import GuestSession
from app.modules.hotels.models import Hotel
from app.modules.requests.models import (
    CLOSED_STATUSES,
    ActorType,
    Request,
    RequestEvent,
    RequestEventType,
    RequestStatus,
)
from app.modules.requests.payload import validate_payload
from app.modules.requests.state import (
    ASSIGNING_STATUSES,
    GUEST_TRANSITIONS,
    STAFF_TRANSITIONS,
    check_transition,
)
from app.modules.rooms.models import Room
from app.modules.staff.models import StaffUser

OPEN_STATUSES = tuple(status for status in RequestStatus if status not in CLOSED_STATUSES)


class ServiceUnavailable(AppError):
    status_code = 422
    code = "service_unavailable"
    message = "This service is not available in the hotel"


class IdempotencyKeyReused(AppError):
    status_code = 422
    code = "idempotency_key_reused"
    message = "Idempotency-Key was already used with different request data"


class RequestStillOpen(AppError):
    status_code = 409
    code = "request_still_open"
    message = "Feedback can be left after the request is closed"


class FeedbackAlreadyGiven(AppError):
    status_code = 409
    code = "feedback_already_given"
    message = "Feedback for this request was already recorded"


# Оценка гостя живёт событием, а не колонкой: request_events append-only, и «палец вверх»
# — такая же часть истории заявки, как смена статуса. Колонка потребовала бы миграцию
# и UPDATE по таблице, которого у приложения нет.
FEEDBACK_KEY = "feedback"


@dataclass(frozen=True, slots=True)
class CreatedRequest:
    request: Request
    replayed: bool          # ключ уже использовался — вернули ту же заявку


async def allocate_request_number(session: AsyncSession, hotel_id: UUID) -> int:
    """Следующий человекочитаемый номер заявки отеля («Заявка #42»).

    UPDATE ... RETURNING берёт row lock на строку отеля до конца транзакции:
    параллельные заявки одного отеля получают номера по очереди, без гонок,
    а откат транзакции откатывает и счётчик — номера идут без дыр.
    Для потока заявок одной гостиницы такая сериализация незаметна.
    """
    stmt = (
        update(Hotel)
        .where(Hotel.id == hotel_id)
        .values(last_request_number=Hotel.last_request_number + 1)
        .returning(Hotel.last_request_number)
        .execution_options(synchronize_session=False)
    )
    return (await session.execute(stmt)).scalar_one()


async def enabled_services(session: AsyncSession) -> list[ServiceType]:
    """Услуги, включённые у отеля (тенант задан сессией)."""
    return list(
        (
            await session.execute(
                select(ServiceType)
                .join(HotelService, HotelService.service_type_id == ServiceType.id)
                .where(ServiceType.is_active.is_(True), HotelService.is_enabled.is_(True))
                .order_by(HotelService.sort_order, ServiceType.code)
            )
        ).scalars()
    )


async def create_request(
    session: AsyncSession,
    *,
    hotel_id: UUID,
    guest_session_id: UUID,
    room_id: UUID,
    service_code: str,
    payload: dict[str, Any],
    locale: str,
    idempotency_key: str,
) -> CreatedRequest:
    """Заявка гостя. Повтор с тем же Idempotency-Key возвращает уже созданную.

    Блокировка строки гостевой сессии сериализует повторы одного гостя: второй
    запрос ждёт первый и видит его результат. Частичный уникальный индекс на
    (hotel_id, guest_session_id, idempotency_key) — страховка на случай гонки
    в обход этого пути.
    """
    await session.execute(
        select(GuestSession.id).where(GuestSession.id == guest_session_id).with_for_update()
    )

    existing = (
        await session.execute(
            select(Request, ServiceType.code)
            .join(ServiceType, ServiceType.id == Request.service_type_id)
            .where(
                Request.guest_session_id == guest_session_id,
                Request.idempotency_key == idempotency_key,
            )
        )
    ).one_or_none()
    if existing is not None:
        request, existing_code = existing
        if existing_code != service_code or request.payload != payload:
            raise IdempotencyKeyReused()
        return CreatedRequest(request=request, replayed=True)

    service_type = (
        await session.execute(
            select(ServiceType)
            .join(HotelService, HotelService.service_type_id == ServiceType.id)
            .where(
                ServiceType.code == service_code,
                ServiceType.is_active.is_(True),
                HotelService.is_enabled.is_(True),
            )
        )
    ).scalar_one_or_none()
    if service_type is None:
        raise ServiceUnavailable(details={"service_code": service_code})
    validate_payload(service_type.form_schema, payload)

    request = Request(
        hotel_id=hotel_id,
        number=await allocate_request_number(session, hotel_id),
        room_id=room_id,
        guest_session_id=guest_session_id,
        service_type_id=service_type.id,
        payload=payload,
        locale=locale,
        idempotency_key=idempotency_key,
    )
    session.add(request)
    await session.flush()
    session.add(
        RequestEvent(
            hotel_id=hotel_id,
            request_id=request.id,
            event_type=RequestEventType.CREATED,
            to_status=RequestStatus.NEW,
            actor_type=ActorType.GUEST,
        )
    )
    await session.flush()
    return CreatedRequest(request=request, replayed=False)


async def transition(
    session: AsyncSession,
    *,
    request_id: UUID,
    target: RequestStatus,
    actor_type: ActorType,
    by_staff_id: UUID | None = None,
    guest_session_id: UUID | None = None,
    comment: str | None = None,
    data: dict[str, Any] | None = None,
) -> tuple[Request, bool]:
    """Смена статуса. Возвращает (заявка, изменилась ли).

    Строка заявки берётся FOR UPDATE: два сотрудника, нажавшие «Принять»
    одновременно, не создадут два события. Повтор того же статуса — no-op.

    actor_type обязателен и не выводится из by_staff_id: кнопку в Telegram могли нажать
    без привязанного аккаунта (ночью это единственный способ закрыть заявку), и такое
    действие всё равно идёт по таблице переходов персонала, а не гостя. Умолчания здесь
    не будет: молчаливо ошибиться каналом — значит соврать в истории заявки.
    """
    query = select(Request).where(Request.id == request_id).with_for_update()
    if guest_session_id is not None:      # гость видит только свои заявки
        query = query.where(Request.guest_session_id == guest_session_id)
    request = (await session.execute(query)).scalar_one_or_none()
    if request is None:
        raise NotFound("Request not found")

    table = GUEST_TRANSITIONS if actor_type is ActorType.GUEST else STAFF_TRANSITIONS
    if not check_transition(table, request.status, target):
        return request, False

    previous = request.status
    request.status = target
    request.closed_at = datetime.now(UTC) if target in CLOSED_STATUSES else None
    assigning = by_staff_id is not None and target in ASSIGNING_STATUSES
    if assigning and request.assigned_staff_id is None:
        request.assigned_staff_id = by_staff_id
    session.add(
        RequestEvent(
            hotel_id=request.hotel_id,
            request_id=request.id,
            event_type=RequestEventType.STATUS_CHANGED,
            from_status=previous,
            to_status=target,
            actor_type=actor_type,
            actor_staff_id=by_staff_id,
            data={**(data or {}), **({"comment": comment} if comment else {})},
        )
    )
    await session.flush()
    return request, True


def _staff_columns():
    """Строка ленты: заявка, номер комнаты, услуга, имя исполнителя и оценка гостя.

    Исполнитель и оценка приезжают одним запросом: дашборд показывает их на каждой
    карточке, и отдельный поход в БД на карточку превратил бы ленту в N+1.
    """
    assignee = aliased(StaffUser)
    feedback = (
        select(RequestEvent.data[FEEDBACK_KEY].astext)
        .where(
            RequestEvent.request_id == Request.id,
            RequestEvent.event_type == RequestEventType.COMMENT,
            RequestEvent.data.has_key(FEEDBACK_KEY),
        )
        .order_by(RequestEvent.created_at.desc())
        .limit(1)
        .correlate(Request)
        .scalar_subquery()
    )
    return (
        select(
            Request, Room.number, ServiceType.code, ServiceType.title,
            assignee.full_name, feedback,
        )
        .join(Room, and_(Room.hotel_id == Request.hotel_id, Room.id == Request.room_id))
        .join(ServiceType, ServiceType.id == Request.service_type_id)
        .outerjoin(
            assignee,
            and_(
                assignee.hotel_id == Request.hotel_id,
                assignee.id == Request.assigned_staff_id,
            ),
        )
    )


StaffRow = Row[tuple[Request, str, str, dict, str | None, str | None]]


def _filtered(query, *, room: str | None, service: str | None):
    """Фильтры ленты: номер комнаты и код услуги. Оба — по точному совпадению."""
    if room is not None:
        query = query.where(Room.number == room)
    if service is not None:
        query = query.where(ServiceType.code == service)
    return query


async def list_for_staff(
    session: AsyncSession,
    *,
    scope: str,
    limit: int,
    room: str | None = None,
    service: str | None = None,
) -> list[StaffRow]:
    query = _filtered(_staff_columns(), room=room, service=service)
    if scope == "open":
        # Дашборд ресепшена: незакрытые, самые давние сверху.
        query = query.where(Request.status.in_(OPEN_STATUSES)).order_by(Request.created_at)
    else:
        if scope == "closed":
            query = query.where(Request.status.in_(tuple(CLOSED_STATUSES)))
        query = query.order_by(Request.created_at.desc())
    return list((await session.execute(query.limit(limit))).all())


async def closed_today(
    session: AsyncSession, *, room: str | None = None, service: str | None = None
) -> list[StaffRow]:
    """Колонка «Закрыто сегодня» — по времени отеля, а не по UTC-суткам."""
    query = _filtered(_staff_columns(), room=room, service=service).where(
        Request.status.in_(tuple(CLOSED_STATUSES)),
        Request.closed_at
        >= func.date_trunc("day", func.timezone(Hotel.timezone, func.now())),
    )
    query = query.join(Hotel, Hotel.id == Request.hotel_id).order_by(Request.closed_at.desc())
    return list((await session.execute(query.limit(200))).all())


async def history_page(
    session: AsyncSession,
    *,
    limit: int,
    cursor: tuple[datetime, UUID] | None = None,
    room: str | None = None,
    service: str | None = None,
) -> list[StaffRow]:
    """Страница истории: курсор по (created_at, id).

    Смещение (OFFSET) здесь не годится: пока сотрудник листает, приходят новые заявки
    и страницы разъезжаются. Пара (created_at, id) устойчива и однозначна.
    """
    query = _filtered(_staff_columns(), room=room, service=service)
    if cursor is not None:
        created_at, request_id = cursor
        query = query.where(
            tuple_(Request.created_at, Request.id)
            < tuple_(literal(created_at), literal(request_id))
        )
    query = query.order_by(Request.created_at.desc(), Request.id.desc())
    return list((await session.execute(query.limit(limit))).all())


async def get_for_staff(
    session: AsyncSession, request_id: UUID
) -> StaffRow:
    row = (await session.execute(_staff_columns().where(Request.id == request_id))).one_or_none()
    if row is None:
        raise NotFound("Request not found")
    return row


async def events_for_staff(
    session: AsyncSession, request_id: UUID
) -> list[Row[tuple[RequestEvent, str | None]]]:
    return list(
        (
            await session.execute(
                select(RequestEvent, StaffUser.full_name)
                .outerjoin(
                    StaffUser,
                    and_(
                        StaffUser.hotel_id == RequestEvent.hotel_id,
                        StaffUser.id == RequestEvent.actor_staff_id,
                    ),
                )
                .where(RequestEvent.request_id == request_id)
                .order_by(RequestEvent.created_at, RequestEvent.id)
            )
        ).all()
    )


async def list_for_guest(
    session: AsyncSession, guest_session_id: UUID, *, limit: int = 50
) -> list[Row[tuple[Request, str]]]:
    return list(
        (
            await session.execute(
                select(Request, ServiceType.code)
                .join(ServiceType, ServiceType.id == Request.service_type_id)
                .where(Request.guest_session_id == guest_session_id)
                .order_by(Request.created_at.desc())
                .limit(limit)
            )
        ).all()
    )


async def get_for_guest(
    session: AsyncSession, request_id: UUID, guest_session_id: UUID
) -> Row[tuple[Request, str]]:
    row = (
        await session.execute(
            select(Request, ServiceType.code)
            .join(ServiceType, ServiceType.id == Request.service_type_id)
            .where(Request.id == request_id, Request.guest_session_id == guest_session_id)
        )
    ).one_or_none()
    if row is None:
        raise NotFound("Request not found")
    return row


async def feedback_of(session: AsyncSession, request_id: UUID) -> str | None:
    """Оценка гостя («up»/«down») или None, если её не оставляли."""
    return (
        await session.execute(
            select(RequestEvent.data[FEEDBACK_KEY].astext)
            .where(
                RequestEvent.request_id == request_id,
                RequestEvent.event_type == RequestEventType.COMMENT,
                RequestEvent.data.has_key(FEEDBACK_KEY),
            )
            .order_by(RequestEvent.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def set_feedback(
    session: AsyncSession, *, request_id: UUID, guest_session_id: UUID, rating: str
) -> Request:
    """«Спасибо» или «так себе» по закрытой заявке — одним нажатием и только один раз."""
    request = (
        await session.execute(
            select(Request)
            .where(Request.id == request_id, Request.guest_session_id == guest_session_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if request is None:
        raise NotFound("Request not found")
    if request.status not in CLOSED_STATUSES:
        raise RequestStillOpen()
    if await feedback_of(session, request_id) is not None:
        # Переголосовать нельзя: событие уже ушло в историю и, дальше, в Telegram отелю.
        raise FeedbackAlreadyGiven()

    session.add(
        RequestEvent(
            hotel_id=request.hotel_id,
            request_id=request.id,
            event_type=RequestEventType.COMMENT,
            actor_type=ActorType.GUEST,
            data={FEEDBACK_KEY: rating},
        )
    )
    await session.flush()
    return request


async def status_history(
    session: AsyncSession, request_id: UUID
) -> list[Row[tuple[str, datetime]]]:
    """Только смены статуса — это всё, что видит гость."""
    return list(
        (
            await session.execute(
                select(RequestEvent.to_status, RequestEvent.created_at)
                .where(
                    RequestEvent.request_id == request_id,
                    RequestEvent.to_status.is_not(None),
                )
                .order_by(RequestEvent.created_at, RequestEvent.id)
            )
        ).all()
    )

"""Операции с привязками и данные для сообщений бота."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, NotFound
from app.modules.catalog.models import ServiceType
from app.modules.hotels.models import Hotel
from app.modules.requests import service as requests_service
from app.modules.requests.models import Request, RequestStatus
from app.modules.staff.models import StaffRole, StaffUser
from app.modules.telegram.models import TelegramChat


class ChatTakenByAnotherHotel(AppError):
    status_code = 409
    code = "chat_already_linked"
    message = "This Telegram group is already linked to another hotel"


@dataclass(frozen=True, slots=True)
class RequestCard:
    """Всё, что нужно, чтобы нарисовать сообщение о заявке."""

    request_id: UUID
    number: int
    room_number: str
    status: RequestStatus
    payload: dict[str, Any]
    translation: dict[str, Any] | None
    locale: str
    created_at: Any
    service_title: dict[str, Any]
    form_schema: dict[str, Any]
    assignee: str | None
    feedback: str | None
    hotel_slug: str
    hotel_locale: str


async def link_chat(
    session: AsyncSession, *, hotel_id: UUID, chat_id: int, title: str | None
) -> TelegramChat:
    """Привязать группу к отелю. Чужая группа не перепривязывается молча — 409."""
    existing = (
        await session.execute(select(TelegramChat).where(TelegramChat.chat_id == chat_id))
    ).scalar_one_or_none()
    if existing is not None:
        # RLS: чужую группу этот SELECT не увидит, поэтому проверяем ещё и резолвером.
        existing.title = title or existing.title
        existing.is_active = True
        await session.flush()
        return existing

    foreign = (
        await session.execute(
            text("SELECT hotel_id FROM resolve_telegram_chat(:chat_id)"), {"chat_id": chat_id}
        )
    ).scalar_one_or_none()
    if foreign is not None and UUID(str(foreign)) != hotel_id:
        raise ChatTakenByAnotherHotel()

    chat = TelegramChat(hotel_id=hotel_id, chat_id=chat_id, title=title)
    session.add(chat)
    await session.flush()
    return chat


async def hotel_name(session: AsyncSession) -> str:
    return (await session.execute(select(Hotel.name))).scalar_one()


async def active_chat(session: AsyncSession) -> TelegramChat | None:
    """Группа отеля, куда идут заявки: последняя привязанная из активных.

    Поддерживаемая конфигурация — одна группа на отель. Если админ привязал новую,
    не отвязав старую, заявки идут в новую: иначе «привязал, а ничего не приходит»
    выглядело бы как поломка бота.
    """
    return (
        await session.execute(
            select(TelegramChat)
            .where(TelegramChat.is_active.is_(True))
            .order_by(TelegramChat.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def link_staff(
    session: AsyncSession, *, staff_user_id: UUID, telegram_user_id: int
) -> StaffUser:
    """Привязать Telegram-аккаунт к сотруднику (ровно один аккаунт на сотрудника)."""
    staff = await session.get(StaffUser, staff_user_id)
    if staff is None or not staff.is_active:
        raise NotFound("Staff user not found")
    # Тот же telegram_user_id у другого сотрудника отеля — перевешиваем: человек
    # мог сменить должность, а уникальность в отеле обязана сохраниться.
    await session.execute(
        update(StaffUser)
        .where(StaffUser.telegram_user_id == telegram_user_id, StaffUser.id != staff.id)
        .values(telegram_user_id=None)
        .execution_options(synchronize_session=False)
    )
    staff.telegram_user_id = telegram_user_id
    await session.flush()
    return staff


async def staff_by_telegram(session: AsyncSession, telegram_user_id: int) -> StaffUser | None:
    return (
        await session.execute(
            select(StaffUser).where(
                StaffUser.telegram_user_id == telegram_user_id, StaffUser.is_active.is_(True)
            )
        )
    ).scalar_one_or_none()


async def staff_telegram_id(session: AsyncSession, staff_user_id: UUID) -> int | None:
    return (
        await session.execute(
            select(StaffUser.telegram_user_id).where(StaffUser.id == staff_user_id)
        )
    ).scalar_one_or_none()


async def linked_admins(session: AsyncSession) -> list[StaffUser]:
    """Администраторы отеля с привязанным Telegram — кому писать при эскалации."""
    return list(
        (
            await session.execute(
                select(StaffUser).where(
                    StaffUser.role == StaffRole.HOTEL_ADMIN,
                    StaffUser.is_active.is_(True),
                    StaffUser.telegram_user_id.is_not(None),
                )
            )
        ).scalars()
    )


async def card(session: AsyncSession, request_id: UUID) -> RequestCard:
    """Данные заявки для сообщения: строка ленты + схема формы + отель."""
    row = await requests_service.get_for_staff(session, request_id)
    request, room_number, _service_code, service_title, assignee, feedback = row
    schema = (
        await session.execute(
            select(ServiceType.form_schema).where(ServiceType.id == request.service_type_id)
        )
    ).scalar_one()
    hotel = (await session.execute(select(Hotel))).scalar_one()
    return RequestCard(
        request_id=request.id,
        number=request.number,
        room_number=room_number,
        status=request.status,
        payload=request.payload,
        translation=request.translation,
        locale=request.locale,
        created_at=request.created_at,
        service_title=service_title,
        form_schema=schema,
        assignee=assignee,
        feedback=feedback,
        hotel_slug=hotel.slug,
        hotel_locale=hotel.default_locale,
    )


async def save_translation(
    session: AsyncSession, request_id: UUID, translation: dict[str, Any]
) -> None:
    await session.execute(
        update(Request)
        .where(Request.id == request_id)
        .values(translation=translation)
        .execution_options(synchronize_session=False)
    )

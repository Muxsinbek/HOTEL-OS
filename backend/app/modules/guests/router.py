"""Гость: обмен QR-токена на сессию, свой контекст и список услуг отеля.

QR ведёт на {GUEST_APP_URL}/g/{token}; страница обменивает токен на сессию здесь.
Токен из QR постоянный (до ротации), поэтому наружу он дальше не ходит: работа
идёт по cookie сессии, которую можно отозвать отдельно от таблички на стене.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.rate_limit import RateLimit, by_client_ip
from app.core.security import generate_session_id, hash_opaque_token, keyed_hash, sha256_hex
from app.core.tenancy import TenantContext
from app.db.resolvers import resolve_guest_session, resolve_room_token
from app.db.session import SessionFactory, get_session, tenant_session
from app.modules.guests.cookies import GUEST_SESSION_COOKIE, set_guest_cookies
from app.modules.guests.dependencies import CurrentGuest, get_current_guest
from app.modules.guests.models import GUEST_SESSION_TTL_HOURS, GuestSession
from app.modules.hotels.models import Hotel
from app.modules.requests import events as request_events
from app.modules.requests import service as requests_service
from app.modules.rooms.models import Room

Locale = Annotated[str, Field(pattern="^(en|ru|uz)$")]

# Тишина в шине дольше — отправляем комментарий: иначе прокси и мобильный NAT режут
# «зависшее» соединение, а телефон в кармане этого не замечает.
HEARTBEAT_SECONDS = 20.0
# Поток не вечный: после этого клиент переподключается и получает свежий снимок.
MAX_STREAM_SECONDS = 30 * 60

public_router = APIRouter(prefix="/guest", tags=["guest"])
router = APIRouter(prefix="/guest", tags=["guest"])

DbSession = Annotated[AsyncSession, Depends(get_session)]
Guest = Annotated[CurrentGuest, Depends(get_current_guest)]


class InvalidQr(AppError):
    status_code = 401
    code = "invalid_qr"
    message = "This QR code is no longer valid, please contact reception"


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: Annotated[str, Field(min_length=16, max_length=64)]
    locale: Locale | None = None


class GuestHotel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    default_locale: str


class GuestRoom(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    number: str


class GuestSessionOut(BaseModel):
    expires_at: datetime
    locale: str


class GuestContext(BaseModel):
    hotel: GuestHotel
    room: GuestRoom
    session: GuestSessionOut


class LocaleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locale: Locale


class GuestServiceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    title: dict[str, Any]
    description: dict[str, Any]
    icon: str | None
    form_schema: dict[str, Any]      # по нему страница рисует форму и валидируется payload


async def _by_qr_token(request: Request) -> str | None:
    try:
        body = await request.json()
    except ValueError:
        return None
    token = body.get("token") if isinstance(body, dict) else None
    return keyed_hash(token, purpose="rate_limit_qr") if isinstance(token, str) else None


# Гости отеля сидят за одним NAT — лимит на IP щедрый, основной по самому QR.
scan_ip_limit = RateLimit(by_client_ip, limit=30, window=60, scope="guest_scan_ip")
scan_token_limit = RateLimit(_by_qr_token, limit=20, window=10 * 60, scope="guest_scan_token")


@public_router.post(
    "/sessions",
    response_model=GuestContext,
    dependencies=[Depends(scan_ip_limit), Depends(scan_token_limit)],
)
async def start_session(
    payload: ScanRequest, request: Request, response: Response
) -> GuestContext:
    """Скан QR: токен номера → сессия гостя на 24 часа (cookie).

    Повторный скан того же номера с живой cookie продлевает текущую сессию, а не
    создаёт новую: иначе гость терял бы список своих заявок.
    """
    async with SessionFactory() as session:
        match = await resolve_room_token(session, hash_opaque_token(payload.token))
    if match is None:
        raise InvalidQr()

    tenant = TenantContext(match.hotel_id)
    expires_at = datetime.now(UTC) + timedelta(hours=GUEST_SESSION_TTL_HOURS)
    token = request.cookies.get(GUEST_SESSION_COOKIE, "")
    current = None
    if token:
        async with SessionFactory() as session:
            current = await resolve_guest_session(session, hash_opaque_token(token))
        if current is not None and (
            current.hotel_id != match.hotel_id or current.room_id != match.room_id
        ):
            current = None      # сканируют другой номер — это другая сессия

    async with tenant_session(tenant) as session:
        if current is None:
            token = generate_session_id()
            guest_session = GuestSession(
                hotel_id=match.hotel_id,
                room_id=match.room_id,
                room_token_id=match.room_token_id,
                session_hash=hash_opaque_token(token),
                locale=payload.locale,
                expires_at=expires_at,
            )
            session.add(guest_session)
            await session.flush()
            locale = guest_session.locale
        else:
            values: dict[str, Any] = {"expires_at": expires_at}
            if payload.locale is not None:
                values["locale"] = payload.locale
            locale = (
                await session.execute(
                    update(GuestSession)
                    .where(GuestSession.id == current.guest_session_id)
                    .values(**values)
                    .returning(GuestSession.locale)
                    .execution_options(synchronize_session=False)
                )
            ).scalar_one()

        hotel = (await session.execute(select(Hotel))).scalar_one()
        room = (await session.execute(select(Room).where(Room.id == match.room_id))).scalar_one()

    set_guest_cookies(
        response,
        token=token,
        session_key=sha256_hex(token),
        max_age=GUEST_SESSION_TTL_HOURS * 3600,
    )
    return GuestContext(
        hotel=GuestHotel.model_validate(hotel),
        room=GuestRoom.model_validate(room),
        session=GuestSessionOut(
            expires_at=expires_at, locale=locale or hotel.default_locale
        ),
    )


@router.get("/me", response_model=GuestContext)
async def guest_me(guest: Guest, session: DbSession) -> GuestContext:
    hotel = (await session.execute(select(Hotel))).scalar_one()
    room = (await session.execute(select(Room).where(Room.id == guest.room_id))).scalar_one()
    guest_session = await session.get(GuestSession, guest.guest_session_id)
    assert guest_session is not None
    return GuestContext(
        hotel=GuestHotel.model_validate(hotel),
        room=GuestRoom.model_validate(room),
        session=GuestSessionOut(
            expires_at=guest.expires_at, locale=guest_session.locale or hotel.default_locale
        ),
    )


@router.get("/services", response_model=list[GuestServiceOut])
async def guest_services(guest: Guest, session: DbSession) -> list[GuestServiceOut]:
    """Только услуги, включённые этим отелем, в его порядке."""
    return [
        GuestServiceOut.model_validate(service)
        for service in await requests_service.enabled_services(session)
    ]


@router.patch("/me", response_model=GuestContext)
async def set_locale(
    payload: LocaleUpdate, guest: Guest, session: DbSession
) -> GuestContext:
    """Язык гостя живёт в сессии: телефон один, а язык интерфейса — его выбор."""
    await session.execute(
        update(GuestSession)
        .where(GuestSession.id == guest.guest_session_id)
        .values(locale=payload.locale)
        .execution_options(synchronize_session=False)
    )
    hotel = (await session.execute(select(Hotel))).scalar_one()
    room = (await session.execute(select(Room).where(Room.id == guest.room_id))).scalar_one()
    return GuestContext(
        hotel=GuestHotel.model_validate(hotel),
        room=GuestRoom.model_validate(room),
        session=GuestSessionOut(expires_at=guest.expires_at, locale=payload.locale),
    )


async def _session_alive(hotel_id: Any, guest_session_id: Any) -> bool:
    """Выселили, отозвали QR или истёк срок — поток пора закрывать."""
    async with tenant_session(TenantContext(hotel_id)) as session:
        return bool(
            (
                await session.execute(
                    select(
                        exists().where(
                            GuestSession.id == guest_session_id,
                            GuestSession.revoked_at.is_(None),
                            GuestSession.expires_at > func.now(),
                        )
                    )
                )
            ).scalar_one()
        )


def _sse(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


@router.get("/events")
async def guest_events(request: Request, guest: Guest, session: DbSession) -> StreamingResponse:
    """SSE: статусы своих заявок. Один поток на телефон, экраны фильтруют на клиенте.

    Шина ничего не хранит, поэтому поток открывается снимком текущих статусов: после
    разрыва (лифт, лифт обратно) клиент переподключается и снова видит правду.
    """
    snapshot = [
        {"request_id": str(row[0].id), "number": row[0].number,
         "status": row[0].status.value, "service_code": row[1]}
        for row in await requests_service.list_for_guest(session, guest.guest_session_id)
    ]
    hotel_id, guest_session_id = guest.hotel_id, guest.guest_session_id

    async def stream() -> AsyncIterator[bytes]:
        yield _sse("snapshot", {"requests": snapshot})
        deadline = asyncio.get_running_loop().time() + MAX_STREAM_SECONDS
        events = request_events.subscribe(hotel_id, idle_timeout=HEARTBEAT_SECONDS)
        try:
            async for payload in events:
                if asyncio.get_running_loop().time() >= deadline:
                    yield _sse("closed", {"reason": "max_age"})
                    return
                if payload is None:                      # тишина
                    if not await _session_alive(hotel_id, guest_session_id):
                        yield _sse("closed", {"reason": "session_ended"})
                        return
                    yield b": ping\n\n"
                elif payload.get("guest_session_id") == str(guest_session_id):
                    yield _sse(payload["event"], payload)
        finally:
            await events.aclose()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            # no-transform обязателен: gzip по пути (nginx, Next-прокси перед фронтом)
            # копит кадры в буфере сжатия, и гость узнаёт статус пачкой или никогда.
            "Cache-Control": "no-store, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",     # nginx не должен копить SSE в буфере
        },
    )

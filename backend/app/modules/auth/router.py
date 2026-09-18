from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import NotAuthenticated
from app.core.rate_limit import RateLimit, by_client_ip
from app.core.request_meta import ip_hash, ua_hash, user_agent
from app.core.security import keyed_hash
from app.db.session import get_session
from app.modules.audit import service as audit
from app.modules.audit.service import AuditAction
from app.modules.auth import service
from app.modules.auth.cookies import (
    SESSION_COOKIE,
    clear_session_cookies,
    csrf_token_for,
    set_csrf_cookie,
    set_session_cookies,
)
from app.modules.auth.dependencies import (
    SESSION_GUARD,
    CurrentStaff,
    get_current_staff,
    get_staff_session_record,
    password_change_rate_limit,
)
from app.modules.auth.schemas import (
    LoginRequest,
    LoginResponse,
    MeHotel,
    MeResponse,
    MeSession,
    MeStaff,
    PasswordChangeRequest,
    RevokedSessions,
    normalize_identifier,
)
from app.modules.auth.sessions import StaffSessionRecord, StaffSessionStore, get_session_store
from app.modules.hotels.models import Hotel
from app.modules.requests.models import ActorType
from app.modules.staff.models import StaffUser

router = APIRouter(prefix="/auth", tags=["auth"])

Store = Annotated[StaffSessionStore, Depends(get_session_store)]
Staff = Annotated[CurrentStaff, Depends(get_current_staff)]
SessionRecord = Annotated[StaffSessionRecord, Depends(get_staff_session_record)]
DbSession = Annotated[AsyncSession, Depends(get_session)]


def _meta(request: Request) -> service.ClientMeta:
    return service.ClientMeta(
        ip_hash=ip_hash(request), ua_hash=ua_hash(request), user_agent=user_agent(request)
    )


async def _by_login_pair(request: Request) -> str | None:
    """(hotel_slug, email) из тела запроса. slug ↔ отель 1:1, поэтому ключ по slug
    эквивалентен ключу по hotel_id, но не требует похода в БД до лимитера."""
    try:
        body = await request.json()   # тело уже разобрано FastAPI и закешировано
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    slug, email = body.get("hotel_slug"), body.get("email")
    if not isinstance(slug, str) or not isinstance(email, str):
        return None
    pair = f"{normalize_identifier(slug)}\n{normalize_identifier(email)}"
    return keyed_hash(pair, purpose="rate_limit_login")


login_ip_limit = RateLimit(by_client_ip, limit=10, window=60, scope="login_ip")
login_pair_limit = RateLimit(_by_login_pair, limit=5, window=60, scope="login_pair")


@router.post(
    "/login",
    response_model=LoginResponse,
    dependencies=[Depends(login_ip_limit), Depends(login_pair_limit)],
)
async def login(
    payload: LoginRequest, request: Request, response: Response, store: Store
) -> LoginResponse:
    result = await service.login(
        hotel_slug=payload.hotel_slug,
        email=payload.email,
        password=payload.password,
        meta=_meta(request),
        store=store,
    )
    # Ротация: старая сессия этого браузера (если была) после входа не живёт.
    previous = request.cookies.get(SESSION_COOKIE)
    if previous:
        await store.revoke_sid(previous)
    set_session_cookies(
        response,
        sid=result.sid,
        csrf_token=csrf_token_for(result.record.key_hash),
        max_age=settings.session_absolute_ttl_seconds,
    )
    return LoginResponse(
        staff_user_id=result.record.staff_user_id,
        hotel_id=result.record.hotel_id,
        role=result.record.role,
        must_change_password=result.must_change_password,
    )


# ── Аутентифицированные ручки ───────────────────────────────────

# SESSION_GUARD, а не STAFF_GUARD: эти ручки нужны и с временным паролем —
# узнать о необходимости смены (/me), сменить его или выйти.
authed = APIRouter(dependencies=SESSION_GUARD)


@authed.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request, staff: Staff, record: SessionRecord, session: DbSession, store: Store
) -> Response:
    await store.revoke(record)
    audit.record(
        session, hotel_id=staff.hotel_id, action=AuditAction.LOGOUT,
        actor_type=ActorType.STAFF, actor_staff_id=staff.staff_user_id,
        ip_hash=ip_hash(request), user_agent=user_agent(request),
    )
    result = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookies(result)
    return result


@authed.post("/logout-all", response_model=RevokedSessions)
async def logout_all(
    request: Request, response: Response, staff: Staff, session: DbSession, store: Store
) -> RevokedSessions:
    revoked = await store.revoke_all(staff.staff_user_id)
    audit.record(
        session, hotel_id=staff.hotel_id, action=AuditAction.LOGOUT_ALL,
        actor_type=ActorType.STAFF, actor_staff_id=staff.staff_user_id,
        data={"revoked_sessions": revoked},
        ip_hash=ip_hash(request), user_agent=user_agent(request),
    )
    clear_session_cookies(response)
    return RevokedSessions(revoked_sessions=revoked)


@authed.get("/me", response_model=MeResponse)
async def me(
    response: Response, staff: Staff, record: SessionRecord, session: DbSession
) -> MeResponse:
    user = await session.get(StaffUser, staff.staff_user_id)
    hotel = await session.get(Hotel, staff.hotel_id)
    if user is None or hotel is None:
        raise NotAuthenticated()
    # Самовосстановление CSRF-cookie (удалили руками/истекла раньше сессии).
    remaining = int((record.absolute_expires_at - datetime.now(UTC)).total_seconds())
    set_csrf_cookie(response, csrf_token=csrf_token_for(staff.session_id), max_age=remaining)
    return MeResponse(
        staff=MeStaff.model_validate(user),
        hotel=MeHotel.model_validate(hotel),
        session=MeSession(
            created_at=record.created_at, absolute_expires_at=record.absolute_expires_at
        ),
    )


@authed.post(
    "/password/change",
    response_model=RevokedSessions,
    dependencies=[Depends(password_change_rate_limit)],
)
async def change_password(
    payload: PasswordChangeRequest, request: Request, staff: Staff, session: DbSession,
    store: Store,
) -> RevokedSessions:
    revoked = await service.change_password(
        session=session,
        staff_user_id=staff.staff_user_id,
        hotel_id=staff.hotel_id,
        current_session_id=staff.session_id,
        current_password=payload.current_password,
        new_password=payload.new_password,
        store=store,
        meta=_meta(request),
    )
    return RevokedSessions(revoked_sessions=revoked)


router.include_router(authed)

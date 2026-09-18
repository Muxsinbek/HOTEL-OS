"""Зависимости аутентификации персонала.

Порядок на защищённых роутерах (подключается на уровне роутера):
    get_current_staff         — сессия из Redis + сверка с БД; ставит request.state.tenant
    require_password_changed  — временный пароль не сменён → 403 (только STAFF_GUARD)
    csrf_protect              — для небезопасных методов
    staff_rate_limit          — 120/мин на сессию

STAFF_GUARD   — /staff/**, /admin/**: вся работа, только после смены временного пароля.
SESSION_GUARD — /auth/me, /auth/password/change, /auth/logout, /auth/logout-all: то, что
                нужно, чтобы сменить пароль или уйти, — доступно и с временным паролем.
Router-level зависимости FastAPI выполняет раньше зависимостей эндпоинта, поэтому
get_session в эндпоинте всегда видит уже установленного тенанта — порядок
параметров в сигнатуре хендлера роли не играет.
"""

import hmac
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import Depends, Request
from sqlalchemy import select

from app.core.errors import CsrfFailed, Forbidden, NotAuthenticated, PasswordChangeRequired
from app.core.rate_limit import RateLimit
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.modules.auth.cookies import (
    AUTH_COOKIES,
    CSRF_COOKIE,
    CSRF_HEADER,
    SESSION_COOKIE,
    csrf_token_for,
)
from app.modules.auth.sessions import StaffSessionRecord, StaffSessionStore, get_session_store
from app.modules.hotels.models import Hotel
from app.modules.staff.models import StaffRole, StaffUser

log = structlog.get_logger(__name__)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True, slots=True)
class CurrentStaff:
    staff_user_id: UUID
    hotel_id: UUID
    role: StaffRole          # из БД на момент запроса, не из сессии
    session_id: str          # sha256(sid), не сам sid
    must_change_password: bool = False


def _unauthenticated() -> NotAuthenticated:
    return NotAuthenticated(clear_cookies=AUTH_COOKIES)


async def get_current_staff(
    request: Request,
    store: Annotated[StaffSessionStore, Depends(get_session_store)],
) -> CurrentStaff:
    sid = request.cookies.get(SESSION_COOKIE)
    if not sid:
        raise NotAuthenticated()
    record = await store.resolve(sid)
    if record is None:
        raise _unauthenticated()

    # Сессия жива в Redis, но источник правды — БД: сотрудника могли деактивировать
    # (в т.ч. прямым SQL), отель — заблокировать, роль — поменять.
    async with tenant_session(TenantContext(record.hotel_id)) as session:
        row = (
            await session.execute(
                select(
                    StaffUser.is_active.label("staff_active"),
                    StaffUser.role,
                    StaffUser.must_change_password,
                    Hotel.is_active.label("hotel_active"),
                )
                .join(Hotel, Hotel.id == StaffUser.hotel_id)
                .where(StaffUser.id == record.staff_user_id)
            )
        ).one_or_none()
    if row is None or not row.staff_active or not row.hotel_active:
        revoked = await store.revoke_all(record.staff_user_id)
        log.info(
            "auth.session.revoked_inactive",
            staff_user_id=str(record.staff_user_id),
            hotel_id=str(record.hotel_id),
            revoked_sessions=revoked,
        )
        raise _unauthenticated()

    staff = CurrentStaff(
        staff_user_id=record.staff_user_id,
        hotel_id=record.hotel_id,
        role=StaffRole(row.role),
        session_id=record.key_hash,
        must_change_password=row.must_change_password,
    )
    request.state.tenant = TenantContext(record.hotel_id)
    request.state.staff = staff
    request.state.staff_session = record
    return staff


def get_staff_session_record(request: Request) -> StaffSessionRecord:
    record = getattr(request.state, "staff_session", None)
    if not isinstance(record, StaffSessionRecord):
        raise NotAuthenticated()
    return record


async def csrf_protect(
    request: Request, staff: Annotated[CurrentStaff, Depends(get_current_staff)]
) -> None:
    if request.method in SAFE_METHODS:
        return
    header = request.headers.get(CSRF_HEADER, "").encode()
    cookie = request.cookies.get(CSRF_COOKIE, "").encode()
    expected = csrf_token_for(staff.session_id).encode()
    # Обе проверки выполняются всегда (без short-circuit) и за постоянное время.
    matches_cookie = hmac.compare_digest(header, cookie)
    matches_session = hmac.compare_digest(header, expected)
    if not header or not (matches_cookie & matches_session):
        log.info("auth.csrf.failed", staff_user_id=str(staff.staff_user_id), path=request.url.path)
        raise CsrfFailed()


async def _by_session(request: Request) -> str:
    staff = getattr(request.state, "staff", None)
    if not isinstance(staff, CurrentStaff):
        # Лимит подключён раньше аутентификации — ошибка конфигурации роутера.
        raise RuntimeError("staff_rate_limit requires get_current_staff to run first")
    return staff.session_id


async def _by_staff_user(request: Request) -> str:
    await _by_session(request)
    return str(request.state.staff.staff_user_id)


staff_rate_limit = RateLimit(_by_session, limit=120, window=60, scope="staff")
password_change_rate_limit = RateLimit(
    _by_staff_user, limit=5, window=15 * 60, scope="password_change"
)

async def require_password_changed(
    staff: Annotated[CurrentStaff, Depends(get_current_staff)],
) -> None:
    """Пароль выдан администратором и ещё не сменён → только /auth/*.

    Временные пароли пересылают в рабочих чатах и не меняют — без этого гейта
    такой пароль жил бы вечно.
    """
    if staff.must_change_password:
        raise PasswordChangeRequired()


# Порядок важен: аутентификация (+ тенант) → смена пароля → CSRF → rate limit.
STAFF_GUARD = [
    Depends(get_current_staff),
    Depends(require_password_changed),
    Depends(csrf_protect),
    Depends(staff_rate_limit),
]

SESSION_GUARD = [
    Depends(get_current_staff),
    Depends(csrf_protect),
    Depends(staff_rate_limit),
]


def require_roles(*roles: str) -> Callable[..., Awaitable[CurrentStaff]]:
    """Фабрика зависимостей ролей.

        require_roles("hotel_admin")
        require_roles("hotel_admin", "reception")

    Опечатка в имени роли падает при импорте (ValueError), а не превращается
    в тихий 403 для всех.
    """
    if not roles:
        raise ValueError("require_roles() without roles")
    allowed = frozenset(StaffRole(role) for role in roles)

    async def dependency(
        staff: Annotated[CurrentStaff, Depends(get_current_staff)],
    ) -> CurrentStaff:
        if staff.role not in allowed:
            raise Forbidden()
        return staff

    dependency.__name__ = "require_roles_" + "_".join(sorted(allowed))
    return dependency

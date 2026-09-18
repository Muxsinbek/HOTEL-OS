"""Вход и смена пароля персонала.

Инварианты входа:
- неверный пароль / нет такого email / сотрудник неактивен / отель неактивен или не
  существует → один и тот же ответ (invalid_credentials) и одна и та же работа
  (ровно одна проверка argon2 — настоящая или против dummy-хеша);
<<<<<<< HEAD
- защита от перебора (throttle.py): задержка по паре (аккаунт, IP) и блокировка только
  при распределённой атаке — одинаково для существующих и несуществующих аккаунтов;
- hotel_admin строже: 5 неудач подряд → блокировка 15 минут (счётчик в БД);
=======
- блокировка после N неудач подряд выглядит одинаково и для несуществующих
  аккаунтов («теневая» блокировка в Redis) — иначе account_locked выдавал бы,
  какие email существуют;
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
- argon2 выполняется ВНЕ транзакций БД: соединение из пула не держится ~30 мс
  на CPU-работу, волна логинов не выедает пул у остального API.
"""

<<<<<<< HEAD
import asyncio
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
import math
from dataclasses import dataclass
from datetime import timedelta
from typing import NoReturn
from uuid import UUID

import structlog
<<<<<<< HEAD
from sqlalchemy import and_, case, func, or_, select, update
=======
from sqlalchemy import case, func, or_, select, update
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import AccountLocked, InvalidCredentials, WeakPassword
from app.core.logging import mask_email
from app.core.password_policy import password_problems
from app.core.security import (
    hash_password_async,
    keyed_hash,
    password_needs_rehash,
    verify_dummy_password,
    verify_password_async,
)
from app.core.tenancy import TenantContext
<<<<<<< HEAD
=======
from app.db.redis import redis
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
from app.db.resolvers import resolve_hotel_by_slug
from app.db.session import SessionFactory, tenant_session
from app.modules.audit import service as audit
from app.modules.audit.service import AuditAction
<<<<<<< HEAD
from app.modules.auth import throttle
from app.modules.auth.sessions import StaffSessionRecord, StaffSessionStore
from app.modules.requests.models import ActorType
from app.modules.staff.models import StaffRole, StaffUser

log = structlog.get_logger(__name__)

# Подменяется в тестах, чтобы проверять расписание задержек без реального ожидания.
_sleep = asyncio.sleep

# Счётчик неудач подряд не растёт бесконечно (smallint): для reception он
# информационный, блокировки по нему нет.
_FAILED_ATTEMPTS_CAP = 1000

=======
from app.modules.auth.sessions import StaffSessionRecord, StaffSessionStore
from app.modules.requests.models import ActorType
from app.modules.staff.models import StaffUser

log = structlog.get_logger(__name__)

>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

class CurrentPasswordInvalid(InvalidCredentials):
    # 400, а не 401: сессия валидна, фронт не должен воспринимать это как «разлогинен».
    status_code = 400
    message = "Current password is incorrect"


@dataclass(frozen=True, slots=True)
class ClientMeta:
    ip_hash: str
    ua_hash: str
    user_agent: str


@dataclass(frozen=True, slots=True)
class LoginSuccess:
    sid: str
    record: StaffSessionRecord


<<<<<<< HEAD
@dataclass(frozen=True, slots=True)
class _Attempt:
    hotel_slug: str
    email: str
    password: str
    meta: ClientMeta
    account: str          # throttle.account_key(slug, email)


=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
def _locked(retry_after: int) -> AccountLocked:
    retry_after = max(1, retry_after)
    return AccountLocked(
        details={"retry_after": retry_after}, headers={"Retry-After": str(retry_after)}
    )


<<<<<<< HEAD
=======
# ── Теневая блокировка для несуществующих аккаунтов (Redis) ─────

_SHADOW_KEY = "login_shadow:{}"
_SHADOW_TTL = 7 * 24 * 3600
_SHADOW_CHECK = redis.register_script("""
local locked_until = tonumber(redis.call('HGET', KEYS[1], 'locked_until') or '0')
local now = tonumber(redis.call('TIME')[1])
if locked_until > now then return locked_until - now end
return 0
""")
_SHADOW_FAIL = redis.register_script("""
local failed = redis.call('HINCRBY', KEYS[1], 'failed', 1)
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
if failed >= tonumber(ARGV[1]) then
    local now = tonumber(redis.call('TIME')[1])
    redis.call('HSET', KEYS[1], 'failed', 0, 'locked_until', now + tonumber(ARGV[2]))
    return tonumber(ARGV[2])
end
return 0
""")


def _shadow_key(hotel_slug: str, email: str) -> str:
    return _SHADOW_KEY.format(keyed_hash(f"{hotel_slug}\n{email}", purpose="login_shadow"))


>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
# ── Вход ────────────────────────────────────────────────────────


async def login(
    *,
    hotel_slug: str,
    email: str,
    password: str,
    meta: ClientMeta,
    store: StaffSessionStore,
) -> LoginSuccess:
<<<<<<< HEAD
    attempt = _Attempt(
        hotel_slug, email, password, meta, throttle.account_key(hotel_slug, email)
    )

    delay = await throttle.pending_delay(attempt.account, meta.ip_hash)
    if delay:
        log.info(
            "auth.login.delayed", seconds=delay, hotel_slug=hotel_slug, email=mask_email(email)
        )
        await _sleep(delay)

    async with SessionFactory() as session:
        hotel_id = await resolve_hotel_by_slug(session, hotel_slug)
    if hotel_id is None:
        await _fail_without_account(attempt, hotel_id=None, reason="unknown_hotel")
=======
    async with SessionFactory() as session:
        hotel_id = await resolve_hotel_by_slug(session, hotel_slug)
    if hotel_id is None:
        await _fail_without_account(
            hotel_slug=hotel_slug, email=email, password=password, hotel_id=None,
            reason="unknown_hotel", meta=meta,
        )
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

    tenant = TenantContext(hotel_id)
    async with tenant_session(tenant) as session:
        account = (
            await session.execute(
                select(
                    StaffUser.id,
                    StaffUser.password_hash,
                    StaffUser.is_active,
                    StaffUser.role,
                    func.coalesce(StaffUser.locked_until > func.now(), False).label("locked"),
                    func.date_part("epoch", StaffUser.locked_until - func.now()).label("lock_left"),
                ).where(StaffUser.email == email)
            )
        ).one_or_none()
    if account is None:
<<<<<<< HEAD
        await _fail_without_account(attempt, hotel_id=hotel_id, reason="unknown_email")
=======
        await _fail_without_account(
            hotel_slug=hotel_slug, email=email, password=password, hotel_id=hotel_id,
            reason="unknown_email", meta=meta,
        )
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

    if account.locked:
        # Во время блокировки пароль не проверяем вовсе — ни правильный, ни нет.
        async with tenant_session(tenant) as session:
<<<<<<< HEAD
            _audit_failure(session, hotel_id, account.id, "locked", attempt)
        _log_failure("locked", attempt, locked=True)
=======
            _audit_failure(session, hotel_id, account.id, "locked", email, meta)
        _log_failure("locked", hotel_slug, email)
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
        raise _locked(math.ceil(float(account.lock_left)))

    password_ok = await verify_password_async(account.password_hash, password)
    if not (password_ok and account.is_active):
        reason = "bad_password" if not password_ok else "inactive_user"
<<<<<<< HEAD
        await _register_failure(tenant, account.id, StaffRole(account.role), reason, attempt)
=======
        await _register_failure(tenant, account.id, reason, hotel_slug, email, meta)
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

    new_hash = None
    if password_needs_rehash(account.password_hash):
        new_hash = await hash_password_async(password)
    async with tenant_session(tenant) as session:
        values: dict = {"failed_attempts": 0, "locked_until": None, "last_login_at": func.now()}
        if new_hash is not None:
            values["password_hash"] = new_hash
        role = (
            await session.execute(
                update(StaffUser)
                .where(
                    StaffUser.id == account.id,
                    StaffUser.is_active.is_(True),
                    # параллельные неудачи могли заблокировать аккаунт после проверки выше
                    or_(StaffUser.locked_until.is_(None), StaffUser.locked_until <= func.now()),
                )
                .values(**values)
                .returning(StaffUser.role)
                .execution_options(synchronize_session=False)
            )
        ).scalar_one_or_none()
        if role is None:
            raise InvalidCredentials()
        audit.record(
            session, hotel_id=hotel_id, action=AuditAction.LOGIN_SUCCESS,
            actor_type=ActorType.STAFF, actor_staff_id=account.id,
            data={"password_rehashed": new_hash is not None},
            ip_hash=meta.ip_hash, user_agent=meta.user_agent,
        )

<<<<<<< HEAD
    await throttle.reset_delay(attempt.account, meta.ip_hash)
=======
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    sid, record = await store.create(
        staff_user_id=account.id, hotel_id=hotel_id, role=str(role),
        ip_hash=meta.ip_hash, ua_hash=meta.ua_hash,
    )
    log.info(
        "auth.login.succeeded",
        hotel_id=str(hotel_id), staff_user_id=str(account.id), session=record.key_hash[:12],
        password_rehashed=new_hash is not None,
    )
    return LoginSuccess(sid=sid, record=record)


async def _register_failure(
<<<<<<< HEAD
    tenant: TenantContext, staff_id: UUID, role: StaffRole, reason: str, attempt: _Attempt
) -> NoReturn:
    """Неудача существующего аккаунта: счётчик в БД + общая защита от перебора.

    Блокировка — если это hotel_admin с N-й неудачей подряд, либо если по аккаунту
    идёт распределённая атака. Всё одним UPDATE, атомарно.
    """
    attack = await throttle.record_failure(attempt.account, attempt.meta.ip_hash)
    admin_limit = and_(
        StaffUser.role == StaffRole.HOTEL_ADMIN,
        StaffUser.failed_attempts + 1 >= settings.login_admin_max_failed_attempts,
    )
    lock = or_(admin_limit, attack)
=======
    tenant: TenantContext, staff_id: UUID, reason: str, hotel_slug: str, email: str,
    meta: ClientMeta,
) -> NoReturn:
    """Атомарно +1 к счётчику; на N-й неудаче — блокировка и обнуление счётчика."""
    reached = StaffUser.failed_attempts + 1 >= settings.login_max_failed_attempts
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    lock_for = timedelta(seconds=settings.login_lock_seconds)
    async with tenant_session(tenant) as session:
        failed_after = (
            await session.execute(
                update(StaffUser)
                .where(StaffUser.id == staff_id)
                .values(
<<<<<<< HEAD
                    failed_attempts=case(
                        (admin_limit, 0),
                        else_=func.least(StaffUser.failed_attempts + 1, _FAILED_ATTEMPTS_CAP),
                    ),
                    locked_until=case((lock, func.now() + lock_for), else_=StaffUser.locked_until),
=======
                    failed_attempts=case((reached, 0), else_=StaffUser.failed_attempts + 1),
                    locked_until=case(
                        (reached, func.now() + lock_for), else_=StaffUser.locked_until
                    ),
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
                )
                .returning(StaffUser.failed_attempts)
                .execution_options(synchronize_session=False)
            )
        ).scalar_one()
<<<<<<< HEAD
        admin_locked = role is StaffRole.HOTEL_ADMIN and failed_after == 0
        just_locked = attack or admin_locked
        _audit_failure(session, tenant.hotel_id, staff_id, reason, attempt)
=======
        just_locked = failed_after == 0
        _audit_failure(session, tenant.hotel_id, staff_id, reason, email, meta)
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
        if just_locked:
            audit.record(
                session, hotel_id=tenant.hotel_id, action=AuditAction.LOCKED,
                actor_type=ActorType.SYSTEM, entity_type="staff_user", entity_id=staff_id,
<<<<<<< HEAD
                data={
                    "reason": "admin_failed_attempts" if admin_locked else "distributed_attack",
                    "lock_seconds": settings.login_lock_seconds,
                },
                ip_hash=attempt.meta.ip_hash, user_agent=attempt.meta.user_agent,
            )
    _log_failure(reason, attempt, locked=just_locked)
=======
                data={"lock_seconds": settings.login_lock_seconds},
                ip_hash=meta.ip_hash, user_agent=meta.user_agent,
            )
    _log_failure(reason, hotel_slug, email, locked=just_locked)
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
    if just_locked:
        raise _locked(settings.login_lock_seconds)
    raise InvalidCredentials()


async def _fail_without_account(
<<<<<<< HEAD
    attempt: _Attempt, *, hotel_id: UUID | None, reason: str
) -> NoReturn:
    """Ветка «аккаунта нет»: та же работа и те же ответы, что у reception-аккаунта."""
    retry_after = await throttle.shadow_lock_left(attempt.account)
    if retry_after:
        reason = "locked"
    else:
        await verify_dummy_password(attempt.password)
        if await throttle.record_failure(attempt.account, attempt.meta.ip_hash):
            await throttle.shadow_lock(attempt.account)
            retry_after = settings.login_lock_seconds

    if hotel_id is not None:   # для неизвестного/неактивного отеля писать аудит некуда
        async with tenant_session(TenantContext(hotel_id)) as session:
            _audit_failure(session, hotel_id, None, reason, attempt)
    _log_failure(reason, attempt, locked=retry_after > 0)
    if retry_after:
=======
    *, hotel_slug: str, email: str, password: str, hotel_id: UUID | None, reason: str,
    meta: ClientMeta,
) -> NoReturn:
    """Ветка «аккаунта нет»: та же работа и те же ответы, что у настоящего аккаунта."""
    key = _shadow_key(hotel_slug, email)
    retry_after = int(await _SHADOW_CHECK(keys=[key]))
    if retry_after == 0:
        await verify_dummy_password(password)
        retry_after = int(
            await _SHADOW_FAIL(
                keys=[key],
                args=[settings.login_max_failed_attempts, settings.login_lock_seconds, _SHADOW_TTL],
            )
        )
    else:
        reason = "locked"

    if hotel_id is not None:   # для неизвестного/неактивного отеля писать аудит некуда
        async with tenant_session(TenantContext(hotel_id)) as session:
            _audit_failure(session, hotel_id, None, reason, email, meta)
    _log_failure(reason, hotel_slug, email, locked=retry_after > 0)
    if retry_after > 0:
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
        raise _locked(retry_after)
    raise InvalidCredentials()


def _audit_failure(
<<<<<<< HEAD
    session: AsyncSession, hotel_id: UUID, staff_id: UUID | None, reason: str, attempt: _Attempt
=======
    session: AsyncSession, hotel_id: UUID, staff_id: UUID | None, reason: str, email: str,
    meta: ClientMeta,
>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
) -> None:
    audit.record(
        session, hotel_id=hotel_id, action=AuditAction.LOGIN_FAILED,
        actor_type=ActorType.SYSTEM,
        entity_type="staff_user" if staff_id else None, entity_id=staff_id,
        data={
            "reason": reason,
<<<<<<< HEAD
            "email": mask_email(attempt.email),
            "email_hash": keyed_hash(attempt.email, purpose="email"),
        },
        ip_hash=attempt.meta.ip_hash, user_agent=attempt.meta.user_agent,
    )


def _log_failure(reason: str, attempt: _Attempt, *, locked: bool = False) -> None:
    log.info(
        "auth.login.failed",
        reason=reason, hotel_slug=attempt.hotel_slug, email=mask_email(attempt.email),
        locked=locked,
    )


# ── Разблокировка ───────────────────────────────────────────────


async def clear_login_protection(*, hotel_slug: str, email: str) -> None:
    """Сбросить Redis-состояние защиты входа аккаунта (при разблокировке hotel_admin'ом).

    Без этого окно распределённой атаки заблокировало бы аккаунт снова
    на первой же опечатке после разблокировки.
    """
    await throttle.clear(throttle.account_key(hotel_slug, email))


=======
            "email": mask_email(email),
            "email_hash": keyed_hash(email, purpose="email"),
        },
        ip_hash=meta.ip_hash, user_agent=meta.user_agent,
    )


def _log_failure(reason: str, hotel_slug: str, email: str, *, locked: bool = False) -> None:
    log.info(
        "auth.login.failed",
        reason=reason, hotel_slug=hotel_slug, email=mask_email(email), locked=locked,
    )


>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f
# ── Смена пароля ────────────────────────────────────────────────


async def change_password(
    *,
    session: AsyncSession,
    staff_user_id: UUID,
    hotel_id: UUID,
    current_session_id: str,
    current_password: str,
    new_password: str,
    store: StaffSessionStore,
    meta: ClientMeta,
) -> int:
    """Меняет пароль и отзывает все остальные сессии. Возвращает число отозванных."""
    user = (
        await session.execute(
            select(StaffUser).where(StaffUser.id == staff_user_id).with_for_update()
        )
    ).scalar_one()
    if not await verify_password_async(user.password_hash, current_password):
        log.info("auth.password_change.rejected", staff_user_id=str(staff_user_id))
        raise CurrentPasswordInvalid()

    problems = password_problems(
        new_password, email=user.email, current_password=current_password
    )
    if problems:
        raise WeakPassword(details={"reasons": problems})

    user.password_hash = await hash_password_async(new_password)
    await session.flush()
    # Сначала отзыв, потом коммит (в get_session): если коммит упадёт, другие
    # устройства просто перелогинятся. Обратный порядок хуже — сессии угонщика
    # пережили бы смену пароля.
    revoked = await store.revoke_all(staff_user_id, except_key_hash=current_session_id)
    audit.record(
        session, hotel_id=hotel_id, action=AuditAction.PASSWORD_CHANGED,
        actor_type=ActorType.STAFF, actor_staff_id=staff_user_id,
        data={"revoked_sessions": revoked}, ip_hash=meta.ip_hash, user_agent=meta.user_agent,
    )
    log.info(
        "auth.password_changed", staff_user_id=str(staff_user_id), revoked_sessions=revoked
    )
    return revoked
<<<<<<< HEAD
=======

>>>>>>> 53c0f7eb920dad014fbaf9d12656184ff0b5a69f

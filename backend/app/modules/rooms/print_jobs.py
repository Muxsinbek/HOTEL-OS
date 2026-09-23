"""Окно повторной печати QR-табличек (24 часа).

Печать = выпуск: в БД хранится только sha256(token). Но принтер жуёт листы, а файл
закрывают — и перевыпуск ради перепечатки убивает уже наклеенные таблички. Поэтому
после выпуска токены задания печати кладутся в Redis с TTL 24 ч, и тот же PDF можно
скачать ещё раз без ротации.

В Redis они лежат шифротекстом (AES-GCM, ключ из env — см. app/core/crypto): TTL не
спасает от AOF/RDB, бэкапов и реплик, где дамп живёт дольше суток, а без ключа дамп
бесполезен. Ключ в Redis не попадает ни в каком виде.

При повторной загрузке в PDF попадают только QR, которые всё ещё действуют: номер,
перевыпущенный или отозванный после печати, из задания выпадает.

    qr_print_job:{job_id}     JSON задания, TTL 24 ч
    qr_print_jobs:{hotel_id}  ZSET job_id → момент истечения (для списка заданий отеля)
"""

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog

from app.core.config import settings
from app.core.crypto import DecryptionFailed, seal, unseal
from app.core.errors import AppError
from app.core.ids import uuid7
from app.db.redis import redis

log = structlog.get_logger(__name__)

JOB_KEY = "qr_print_job:{job_id}"
HOTEL_JOBS_KEY = "qr_print_jobs:{hotel_id}"


class ReprintDisabled(AppError):
    status_code = 409
    code = "reprint_disabled"
    message = "Re-printing is disabled for this installation; reissue the QR instead"


def _aad(job_id: UUID, room_id: UUID) -> str:
    """Шифротекст привязан к заданию и номеру: переставить его некуда."""
    return f"qr_print_job:{job_id}:{room_id}"


@dataclass(frozen=True, slots=True)
class PrintedPlate:
    room_id: UUID
    room_number: str
    token: str                    # сырой токен: в памяти — да, в Redis — шифротекстом


@dataclass(frozen=True, slots=True)
class PrintJob:
    id: UUID
    hotel_id: UUID
    created_by: UUID
    created_at: datetime
    expires_at: datetime
    plates: tuple[PrintedPlate, ...]

    def to_json(self) -> str:
        data = asdict(self)
        for plate, raw in zip(data["plates"], self.plates, strict=True):
            plate["token"] = seal(raw.token, aad=_aad(self.id, raw.room_id))
        return json.dumps(data, default=str)

    @classmethod
    def from_json(cls, raw: str) -> "PrintJob":
        """DecryptionFailed — ключ сменился или значение испорчено: задание непригодно."""
        data = json.loads(raw)
        job_id = UUID(data["id"])
        return cls(
            id=job_id,
            hotel_id=UUID(data["hotel_id"]),
            created_by=UUID(data["created_by"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            expires_at=datetime.fromisoformat(data["expires_at"]),
            plates=tuple(_plate_from_json(job_id, p) for p in data["plates"]),
        )


def _plate_from_json(job_id: UUID, data: dict) -> PrintedPlate:
    room_id = UUID(data["room_id"])
    return PrintedPlate(
        room_id=room_id,
        room_number=data["room_number"],
        token=unseal(data["token"], aad=_aad(job_id, room_id)),
    )


def new_job(
    *, hotel_id: UUID, created_by: UUID, plates: list[PrintedPlate], job_id: UUID | None = None
) -> PrintJob:
    now = datetime.now(UTC)
    return PrintJob(
        id=job_id or uuid7(),
        hotel_id=hotel_id,
        created_by=created_by,
        created_at=now,
        expires_at=now + timedelta(seconds=settings.qr_print_job_ttl_seconds),
        plates=tuple(plates),
    )


async def save(job: PrintJob) -> bool:
    """False — окно перепечатки выключено, задание не сохранено."""
    if not settings.print_reprint_enabled:
        return False
    ttl = settings.qr_print_job_ttl_seconds
    index = HOTEL_JOBS_KEY.format(hotel_id=job.hotel_id)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.set(JOB_KEY.format(job_id=job.id), job.to_json(), ex=ttl)
        pipe.zadd(index, {str(job.id): job.expires_at.timestamp()})
        pipe.zremrangebyscore(index, "-inf", datetime.now(UTC).timestamp())
        pipe.expire(index, ttl)
        await pipe.execute()
    return True


async def load(job_id: UUID, *, hotel_id: UUID) -> PrintJob | None:
    """Задание этого отеля или None (истекло, не существует, чужой отель, не читается)."""
    if not settings.print_reprint_enabled:
        raise ReprintDisabled()
    raw = await redis.get(JOB_KEY.format(job_id=job_id))
    if raw is None:
        return None
    job = _decode(raw)
    return job if job is not None and job.hotel_id == hotel_id else None


def _decode(raw: str) -> PrintJob | None:
    try:
        return PrintJob.from_json(raw)
    except (DecryptionFailed, ValueError, KeyError):
        # Сменили PRINT_TOKEN_KEY (или дамп подменили) — перепечатать нельзя, но и
        # ронять запрос незачем: задание просто не существует.
        log.warning("print_job.undecryptable", exc_info=True)
        return None


async def list_jobs(hotel_id: UUID) -> list[PrintJob]:
    if not settings.print_reprint_enabled:
        raise ReprintDisabled()
    index = HOTEL_JOBS_KEY.format(hotel_id=hotel_id)
    await redis.zremrangebyscore(index, "-inf", datetime.now(UTC).timestamp())
    job_ids = await redis.zrevrange(index, 0, -1)
    if not job_ids:
        return []
    raws = await redis.mget([JOB_KEY.format(job_id=job_id) for job_id in job_ids])
    jobs = [job for raw in raws if raw is not None and (job := _decode(raw)) is not None]
    return sorted(
        (job for job in jobs if job.hotel_id == hotel_id),
        key=lambda job: job.created_at,
        reverse=True,
    )

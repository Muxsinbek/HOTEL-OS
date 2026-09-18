"""Окно повторной печати QR-табличек (24 часа).

Печать = выпуск: в БД хранится только sha256(token). Но принтер жуёт листы, а файл
закрывают — и перевыпуск ради перепечатки убивает уже наклеенные таблички. Поэтому
после выпуска сырые токены задания печати кладутся в Redis с TTL 24 ч, и тот же PDF
можно скачать ещё раз без ротации. БД по-прежнему не содержит рабочих QR; окно
короткое и явное.

При повторной загрузке в PDF попадают только QR, которые всё ещё действуют: номер,
перевыпущенный или отозванный после печати, из задания выпадает.

    qr_print_job:{job_id}     JSON задания, TTL 24 ч
    qr_print_jobs:{hotel_id}  ZSET job_id → момент истечения (для списка заданий отеля)
"""

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.config import settings
from app.core.ids import uuid7
from app.db.redis import redis

JOB_KEY = "qr_print_job:{job_id}"
HOTEL_JOBS_KEY = "qr_print_jobs:{hotel_id}"


@dataclass(frozen=True, slots=True)
class PrintedPlate:
    room_id: UUID
    room_number: str
    token: str                    # сырой токен — только здесь и только 24 часа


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
        return json.dumps(data, default=str)

    @classmethod
    def from_json(cls, raw: str) -> "PrintJob":
        data = json.loads(raw)
        return cls(
            id=UUID(data["id"]),
            hotel_id=UUID(data["hotel_id"]),
            created_by=UUID(data["created_by"]),
            created_at=datetime.fromisoformat(data["created_at"]),
            expires_at=datetime.fromisoformat(data["expires_at"]),
            plates=tuple(
                PrintedPlate(UUID(p["room_id"]), p["room_number"], p["token"])
                for p in data["plates"]
            ),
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


async def save(job: PrintJob) -> None:
    ttl = settings.qr_print_job_ttl_seconds
    index = HOTEL_JOBS_KEY.format(hotel_id=job.hotel_id)
    async with redis.pipeline(transaction=True) as pipe:
        pipe.set(JOB_KEY.format(job_id=job.id), job.to_json(), ex=ttl)
        pipe.zadd(index, {str(job.id): job.expires_at.timestamp()})
        pipe.zremrangebyscore(index, "-inf", datetime.now(UTC).timestamp())
        pipe.expire(index, ttl)
        await pipe.execute()


async def load(job_id: UUID, *, hotel_id: UUID) -> PrintJob | None:
    """Задание этого отеля или None (истекло, не существует, чужой отель)."""
    raw = await redis.get(JOB_KEY.format(job_id=job_id))
    if raw is None:
        return None
    job = PrintJob.from_json(raw)
    return job if job.hotel_id == hotel_id else None


async def list_jobs(hotel_id: UUID) -> list[PrintJob]:
    index = HOTEL_JOBS_KEY.format(hotel_id=hotel_id)
    await redis.zremrangebyscore(index, "-inf", datetime.now(UTC).timestamp())
    job_ids = await redis.zrevrange(index, 0, -1)
    if not job_ids:
        return []
    raws = await redis.mget([JOB_KEY.format(job_id=job_id) for job_id in job_ids])
    jobs = [PrintJob.from_json(raw) for raw in raws if raw is not None]
    return sorted(
        (job for job in jobs if job.hotel_id == hotel_id),
        key=lambda job: job.created_at,
        reverse=True,
    )

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import (
    LOCALES_SQL,
    Base,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    pg_enum,
)


class RequestStatus(StrEnum):
    NEW = "new"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    CANCELLED = "cancelled"


CLOSED_STATUSES = frozenset({RequestStatus.DONE, RequestStatus.CANCELLED})

REQUEST_STATUS = pg_enum(RequestStatus, "request_status")


class ActorType(StrEnum):
    GUEST = "guest"
    STAFF = "staff"
    TELEGRAM = "telegram"   # кнопка в Telegram-группе от пользователя, не связанного со staff
    SYSTEM = "system"


class RequestEventType(StrEnum):
    CREATED = "created"
    STATUS_CHANGED = "status_changed"
    ASSIGNED = "assigned"
    COMMENT = "comment"


ACTOR_TYPES_SQL = ", ".join(f"'{a}'" for a in ActorType)
EVENT_TYPES_SQL = ", ".join(f"'{e}'" for e in RequestEventType)


class Request(UUIDPrimaryKeyMixin, TenantMixin, TimestampMixin, Base):
    """Заявка гостя. payload валидируется по service_types.form_schema в сервисе."""

    __tablename__ = "requests"

    number: Mapped[int]                                   # per-hotel, из hotels.last_request_number
    room_id: Mapped[uuid.UUID]
    guest_session_id: Mapped[uuid.UUID | None]
    service_type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("service_types.id"))
    status: Mapped[RequestStatus] = mapped_column(
        REQUEST_STATUS, default=RequestStatus.NEW, server_default=RequestStatus.NEW.value
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=text("'{}'::jsonb")
    )
    locale: Mapped[str] = mapped_column(String(2))       # язык гостя — для ответов/уведомлений
    assigned_staff_id: Mapped[uuid.UUID | None]
    closed_at: Mapped[datetime | None]
    # Idempotency-Key гостевого запроса на создание: повтор (сеть моргнула, двойной тап)
    # возвращает уже созданную заявку. Уникален в пределах гостевой сессии.
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    # Перевод текстовых полей payload на язык отеля: {"to": "ru", "fields": {...}}.
    # Заполняет воркер (переводчик за интерфейсом, таймаут 2 с); пусто — перевода нет,
    # и это нормально: заявка показывается и отправляется как есть.
    translation: Mapped[dict[str, Any] | None]

    __table_args__ = (
        # Составные FK: ссылка на номер/сессию/сотрудника ДРУГОГО отеля невозможна
        # на уровне БД, даже при баге в коде.
        ForeignKeyConstraint(["hotel_id", "room_id"], ["rooms.hotel_id", "rooms.id"]),
        ForeignKeyConstraint(
            ["hotel_id", "guest_session_id"], ["guest_sessions.hotel_id", "guest_sessions.id"]
        ),
        ForeignKeyConstraint(
            ["hotel_id", "assigned_staff_id"], ["staff_users.hotel_id", "staff_users.id"]
        ),
        UniqueConstraint("hotel_id", "id"),
        UniqueConstraint("hotel_id", "number"),
        Index("ix_requests_hotel_id_status_created_at", "hotel_id", "status", "created_at"),
        Index("ix_requests_hotel_id_room_id_created_at", "hotel_id", "room_id", "created_at"),
        Index("ix_requests_hotel_id_guest_session_id", "hotel_id", "guest_session_id"),
        Index(
            "uq_requests_hotel_id_guest_session_id_idempotency_key",
            "hotel_id",
            "guest_session_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        CheckConstraint("number > 0", name="number_positive"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_is_object"),
        CheckConstraint(f"locale IN ({LOCALES_SQL})", name="locale"),
        CheckConstraint(
            "(status IN ('done', 'cancelled')) = (closed_at IS NOT NULL)",
            name="closed_at_matches_status",
        ),
    )


class RequestEvent(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """История заявки. Append-only: у приложения нет UPDATE/DELETE на эту таблицу."""

    __tablename__ = "request_events"

    request_id: Mapped[uuid.UUID]
    event_type: Mapped[str] = mapped_column(String(32))
    from_status: Mapped[RequestStatus | None] = mapped_column(REQUEST_STATUS)
    to_status: Mapped[RequestStatus | None] = mapped_column(REQUEST_STATUS)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_staff_id: Mapped[uuid.UUID | None]
    data: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        ForeignKeyConstraint(["hotel_id", "request_id"], ["requests.hotel_id", "requests.id"]),
        ForeignKeyConstraint(
            ["hotel_id", "actor_staff_id"], ["staff_users.hotel_id", "staff_users.id"]
        ),
        Index(
            "ix_request_events_hotel_id_request_id_created_at",
            "hotel_id",
            "request_id",
            "created_at",
        ),
        CheckConstraint(f"event_type IN ({EVENT_TYPES_SQL})", name="event_type"),
        CheckConstraint(f"actor_type IN ({ACTOR_TYPES_SQL})", name="actor_type"),
        CheckConstraint(
            "event_type <> 'status_changed' OR to_status IS NOT NULL",
            name="status_change_has_to_status",
        ),
        CheckConstraint(
            "actor_type <> 'staff' OR actor_staff_id IS NOT NULL", name="staff_actor_has_id"
        ),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="data_is_object"),
    )

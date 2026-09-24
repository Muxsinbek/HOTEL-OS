from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.requests.models import RequestStatus

Locale = Annotated[str, Field(pattern="^(en|ru|uz)$")]


class GuestRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_code: Annotated[str, Field(min_length=2, max_length=32)]
    payload: dict[str, Any] = Field(default_factory=dict)
    locale: Locale | None = None     # не задан — язык сессии, иначе язык отеля


class StatusChange(BaseModel):
    status: RequestStatus
    at: datetime


class GuestRequestOut(BaseModel):
    id: UUID
    number: int
    service_code: str
    status: RequestStatus
    payload: dict[str, Any]
    locale: str
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


Rating = Literal["up", "down"]


class GuestRequestDetail(GuestRequestOut):
    history: list[StatusChange]
    feedback: Rating | None = None      # оценка гостя по закрытой заявке


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: Rating


class TransitionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    to_status: RequestStatus
    comment: Annotated[str, Field(max_length=500)] | None = None


class StaffRequestOut(BaseModel):
    id: UUID
    number: int
    room_number: str
    room_id: UUID
    service_code: str
    service_title: dict[str, Any]
    status: RequestStatus
    payload: dict[str, Any]
    # Перевод текстовых полей payload на язык отеля: {"to": "ru", "fields": {...}}.
    translation: dict[str, Any] | None
    locale: str
    assigned_staff_id: UUID | None
    assigned_staff_name: str | None
    feedback: Rating | None
    created_at: datetime
    updated_at: datetime
    closed_at: datetime | None


class HistoryPage(BaseModel):
    items: list["StaffRequestOut"]
    next_cursor: str | None = None      # null — дальше ничего нет


class StaffEventOut(BaseModel):
    event_type: str
    from_status: RequestStatus | None
    to_status: RequestStatus | None
    actor_type: str
    actor_staff_id: UUID | None
    actor_name: str | None
    data: dict[str, Any]
    created_at: datetime


class StaffRequestDetail(StaffRequestOut):
    events: list[StaffEventOut]


class StaffServiceOut(BaseModel):
    """Услуга со схемой формы: дашборд рисует по ней payload заявки словами."""

    model_config = ConfigDict(from_attributes=True)

    code: str
    title: dict[str, Any]
    description: dict[str, Any]
    icon: str | None
    form_schema: dict[str, Any]

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.staff.models import StaffRole

# Пароли: repr=False — не попадут в repr/логи модели. Верхняя граница — защита
# от хеширования мегабайтных строк (сама политика — в app/core/password_policy.py).
Password = Annotated[str, Field(min_length=1, max_length=256, repr=False)]


def normalize_identifier(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hotel_slug: Annotated[str, Field(min_length=1, max_length=63)]
    email: Annotated[str, Field(min_length=3, max_length=254)]
    password: Password

    _normalize = field_validator("hotel_slug", "email", mode="before")(normalize_identifier)


class LoginResponse(BaseModel):
    staff_user_id: UUID
    hotel_id: UUID
    role: StaffRole
    must_change_password: bool     # true → до смены доступны только /auth/*


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: Password
    new_password: Password


class RevokedSessions(BaseModel):
    revoked_sessions: int


class MeStaff(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    role: StaffRole
    locale: str
    last_login_at: datetime | None
    must_change_password: bool


class MeHotel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    slug: str
    name: str
    timezone: str
    default_locale: str


class MeSession(BaseModel):
    created_at: datetime
    absolute_expires_at: datetime


class MeResponse(BaseModel):
    staff: MeStaff
    hotel: MeHotel
    session: MeSession

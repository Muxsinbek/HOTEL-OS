import re
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.auth.schemas import Password
from app.modules.staff.models import StaffRole

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

Locale = Literal["en", "ru", "uz"]
FullName = Annotated[str, Field(min_length=1, max_length=200)]


class StaffOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    role: StaffRole
    is_active: bool
    locale: str
    last_login_at: datetime | None
    failed_attempts: int
    locked_until: datetime | None
    must_change_password: bool       # вошёл с выданным паролем и ещё не сменил его


class StaffCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Annotated[str, Field(min_length=3, max_length=254)]
    full_name: FullName
    role: StaffRole
    locale: Locale = "ru"
    # Не задан — сгенерируем и вернём один раз (почты для приглашений пока нет).
    password: Password | None = None

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not _EMAIL_RE.fullmatch(value):
            raise ValueError("invalid email")
        return value

    @field_validator("full_name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("full_name is empty")
        return value


class StaffUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: FullName | None = None
    role: StaffRole | None = None
    locale: Locale | None = None


class StaffCreated(BaseModel):
    staff: StaffOut
    temporary_password: str | None     # только если пароль сгенерирован; больше нигде не покажем


class PasswordReset(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: Password | None = None


class PasswordResetResult(BaseModel):
    temporary_password: str | None
    revoked_sessions: int

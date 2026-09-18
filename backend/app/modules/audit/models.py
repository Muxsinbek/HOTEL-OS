import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, String, func, text
from sqlalchemy.dialects.postgresql import INET
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TenantMixin, UUIDPrimaryKeyMixin
from app.modules.requests.models import ACTOR_TYPES_SQL


class AuditLog(UUIDPrimaryKeyMixin, TenantMixin, Base):
    """Журнал значимых действий (логины, ротация QR, смена ролей).

    Append-only: у приложения только INSERT/SELECT. Партиционирование по времени —
    когда объём этого потребует, схема к нему готова (hotel_id, created_at).
    """

    __tablename__ = "audit_log"

    actor_type: Mapped[str] = mapped_column(String(16))
    actor_staff_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(String(64))            # "room_token.rotated"
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[uuid.UUID | None]
    data: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'::jsonb"))
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["hotel_id", "actor_staff_id"], ["staff_users.hotel_id", "staff_users.id"]
        ),
        Index("ix_audit_log_hotel_id_created_at", "hotel_id", "created_at"),
        Index(
            "ix_audit_log_hotel_id_entity_type_entity_id", "hotel_id", "entity_type", "entity_id"
        ),
        CheckConstraint(f"actor_type IN ({ACTOR_TYPES_SQL})", name="actor_type"),
        CheckConstraint(
            "actor_type <> 'staff' OR actor_staff_id IS NOT NULL", name="staff_actor_has_id"
        ),
        CheckConstraint("jsonb_typeof(data) = 'object'", name="data_is_object"),
    )

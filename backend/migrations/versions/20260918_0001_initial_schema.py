"""initial schema: hotels, staff, rooms, tokens, guest sessions, services, requests, telegram, audit

Revision ID: 0001
Revises:
Create Date: 2026-09-18

Только структура. RLS, политики, гранты и функции-резолверы — в 0002.

Инварианты мультитенантности, заложенные здесь:
- hotel_id NOT NULL во всех тенант-таблицах и первый столбец всех составных индексов;
- ссылки внутри тенанта — составные FK (hotel_id, x_id) → parent(hotel_id, id):
  строка отеля A физически не может сослаться на номер/сессию/сотрудника отеля B;
- hotel_id → hotels ON DELETE CASCADE (офбординг), внутри тенанта — NO ACTION.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REQUEST_STATUSES = ("new", "accepted", "in_progress", "done", "cancelled")
STAFF_ROLES = ("hotel_admin", "reception")

# create_type=False: типы создаём явно один раз (request_status используется
# в двух таблицах — иначе второй create_table упадёт на повторном CREATE TYPE).
request_status = postgresql.ENUM(*REQUEST_STATUSES, name="request_status", create_type=False)
staff_role = postgresql.ENUM(*STAFF_ROLES, name="staff_role", create_type=False)

JSONB = postgresql.JSONB(astext_type=sa.Text())
EMPTY_JSONB = sa.text("'{}'::jsonb")
NOW = sa.text("now()")
TRUE = sa.text("true")
LOCALES = "'en', 'ru', 'uz'"


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), nullable=False)


def _hotel_id() -> sa.Column:
    return sa.Column("hotel_id", sa.Uuid(), nullable=False)


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=NOW, nullable=False)


def _fk_hotel(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["hotel_id"], ["hotels.id"], name=f"fk_{table}_hotel_id_hotels", ondelete="CASCADE"
    )


def _fk_tenant(table: str, column: str, parent: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["hotel_id", column],
        [f"{parent}.hotel_id", f"{parent}.id"],
        name=f"fk_{table}_hotel_id_{column}_{parent}",
    )


def upgrade() -> None:
    bind = op.get_bind()
    postgresql.ENUM(*REQUEST_STATUSES, name="request_status").create(bind)
    postgresql.ENUM(*STAFF_ROLES, name="staff_role").create(bind)

    # ── hotels (тенант) ─────────────────────────────────────────
    op.create_table(
        "hotels",
        _id(),
        sa.Column("slug", sa.String(63), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=TRUE, nullable=False),
        sa.Column("timezone", sa.String(64), server_default="Asia/Tashkent", nullable=False),
        sa.Column("default_locale", sa.String(2), server_default="ru", nullable=False),
        sa.Column("settings", JSONB, server_default=EMPTY_JSONB, nullable=False),
        sa.Column("last_request_number", sa.Integer(), server_default="0", nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_hotels"),
        sa.UniqueConstraint("slug", name="uq_hotels_slug"),
        sa.CheckConstraint(
            r"slug ~ '^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$'", name=op.f("ck_hotels_slug_format")
        ),
        sa.CheckConstraint(f"default_locale IN ({LOCALES})", name=op.f("ck_hotels_default_locale")),
        sa.CheckConstraint(
            "jsonb_typeof(settings) = 'object'", name=op.f("ck_hotels_settings_is_object")
        ),
        sa.CheckConstraint(
            "last_request_number >= 0", name=op.f("ck_hotels_last_request_number_non_negative")
        ),
    )

    # ── service_types (глобальный справочник, без hotel_id) ─────
    op.create_table(
        "service_types",
        _id(),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("title", JSONB, nullable=False),
        sa.Column("description", JSONB, server_default=EMPTY_JSONB, nullable=False),
        sa.Column("icon", sa.String(32), nullable=True),
        sa.Column("form_schema", JSONB, nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=TRUE, nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default="0", nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_service_types"),
        sa.UniqueConstraint("code", name="uq_service_types_code"),
        sa.CheckConstraint("code ~ '^[a-z][a-z0-9_]{1,31}$'", name=op.f("ck_service_types_code_format")),
        sa.CheckConstraint(
            "jsonb_typeof(title) = 'object'", name=op.f("ck_service_types_title_is_object")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(description) = 'object'", name=op.f("ck_service_types_description_is_object")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(form_schema) = 'object'", name=op.f("ck_service_types_form_schema_is_object")
        ),
    )

    # ── staff_users ─────────────────────────────────────────────
    op.create_table(
        "staff_users",
        _id(),
        _hotel_id(),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("full_name", sa.String(200), nullable=False),
        sa.Column("role", staff_role, nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=TRUE, nullable=False),
        sa.Column("locale", sa.String(2), server_default="ru", nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_staff_users"),
        _fk_hotel("staff_users"),
        sa.UniqueConstraint("hotel_id", "id", name="uq_staff_users_hotel_id_id"),
        sa.UniqueConstraint("hotel_id", "email", name="uq_staff_users_hotel_id_email"),
        sa.CheckConstraint(
            "email = lower(email) AND position('@' IN email) > 1",
            name=op.f("ck_staff_users_email_normalized"),
        ),
        sa.CheckConstraint(f"locale IN ({LOCALES})", name=op.f("ck_staff_users_locale")),
    )

    # ── rooms ───────────────────────────────────────────────────
    op.create_table(
        "rooms",
        _id(),
        _hotel_id(),
        sa.Column("number", sa.String(16), nullable=False),
        sa.Column("floor", sa.SmallInteger(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=TRUE, nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_rooms"),
        _fk_hotel("rooms"),
        sa.UniqueConstraint("hotel_id", "id", name="uq_rooms_hotel_id_id"),
        sa.UniqueConstraint("hotel_id", "number", name="uq_rooms_hotel_id_number"),
        sa.CheckConstraint("length(number) > 0", name=op.f("ck_rooms_number_not_empty")),
    )

    # ── room_tokens ─────────────────────────────────────────────
    op.create_table(
        "room_tokens",
        _id(),
        _hotel_id(),
        sa.Column("room_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        _ts("created_at"),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_room_tokens"),
        _fk_hotel("room_tokens"),
        _fk_tenant("room_tokens", "room_id", "rooms"),
        sa.UniqueConstraint("hotel_id", "id", name="uq_room_tokens_hotel_id_id"),
        sa.UniqueConstraint("token_hash", name="uq_room_tokens_token_hash"),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32", name=op.f("ck_room_tokens_token_hash_sha256")
        ),
    )
    op.create_index("ix_room_tokens_hotel_id_room_id", "room_tokens", ["hotel_id", "room_id"])
    op.create_index(
        "uq_room_tokens_one_active_per_room",
        "room_tokens",
        ["hotel_id", "room_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    # ── guest_sessions ──────────────────────────────────────────
    op.create_table(
        "guest_sessions",
        _id(),
        _hotel_id(),
        sa.Column("room_id", sa.Uuid(), nullable=False),
        sa.Column("room_token_id", sa.Uuid(), nullable=False),
        sa.Column("session_hash", sa.LargeBinary(), nullable=False),
        sa.Column("locale", sa.String(2), nullable=True),
        _ts("created_at"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_guest_sessions"),
        _fk_hotel("guest_sessions"),
        _fk_tenant("guest_sessions", "room_id", "rooms"),
        _fk_tenant("guest_sessions", "room_token_id", "room_tokens"),
        sa.UniqueConstraint("hotel_id", "id", name="uq_guest_sessions_hotel_id_id"),
        sa.UniqueConstraint("session_hash", name="uq_guest_sessions_session_hash"),
        sa.CheckConstraint(
            "octet_length(session_hash) = 32", name=op.f("ck_guest_sessions_session_hash_sha256")
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_guest_sessions_expires_after_created")
        ),
        sa.CheckConstraint(
            f"locale IS NULL OR locale IN ({LOCALES})", name=op.f("ck_guest_sessions_locale")
        ),
    )
    op.create_index(
        "ix_guest_sessions_hotel_id_room_id", "guest_sessions", ["hotel_id", "room_id"]
    )
    op.create_index(
        "ix_guest_sessions_hotel_id_room_token_id",
        "guest_sessions",
        ["hotel_id", "room_token_id"],
    )

    # ── hotel_services ──────────────────────────────────────────
    op.create_table(
        "hotel_services",
        _id(),
        _hotel_id(),
        sa.Column("service_type_id", sa.Uuid(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default=TRUE, nullable=False),
        sa.Column("sort_order", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("settings", JSONB, server_default=EMPTY_JSONB, nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_hotel_services"),
        _fk_hotel("hotel_services"),
        sa.ForeignKeyConstraint(
            ["service_type_id"],
            ["service_types.id"],
            name="fk_hotel_services_service_type_id_service_types",
        ),
        sa.UniqueConstraint(
            "hotel_id", "service_type_id", name="uq_hotel_services_hotel_id_service_type_id"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(settings) = 'object'", name=op.f("ck_hotel_services_settings_is_object")
        ),
    )

    # ── requests ────────────────────────────────────────────────
    op.create_table(
        "requests",
        _id(),
        _hotel_id(),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("room_id", sa.Uuid(), nullable=False),
        sa.Column("guest_session_id", sa.Uuid(), nullable=True),
        sa.Column("service_type_id", sa.Uuid(), nullable=False),
        sa.Column("status", request_status, server_default="new", nullable=False),
        sa.Column("payload", JSONB, server_default=EMPTY_JSONB, nullable=False),
        sa.Column("locale", sa.String(2), nullable=False),
        sa.Column("assigned_staff_id", sa.Uuid(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_requests"),
        _fk_hotel("requests"),
        _fk_tenant("requests", "room_id", "rooms"),
        _fk_tenant("requests", "guest_session_id", "guest_sessions"),
        _fk_tenant("requests", "assigned_staff_id", "staff_users"),
        sa.ForeignKeyConstraint(
            ["service_type_id"],
            ["service_types.id"],
            name="fk_requests_service_type_id_service_types",
        ),
        sa.UniqueConstraint("hotel_id", "id", name="uq_requests_hotel_id_id"),
        sa.UniqueConstraint("hotel_id", "number", name="uq_requests_hotel_id_number"),
        sa.CheckConstraint("number > 0", name=op.f("ck_requests_number_positive")),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'", name=op.f("ck_requests_payload_is_object")
        ),
        sa.CheckConstraint(f"locale IN ({LOCALES})", name=op.f("ck_requests_locale")),
        sa.CheckConstraint(
            "(status IN ('done', 'cancelled')) = (closed_at IS NOT NULL)",
            name=op.f("ck_requests_closed_at_matches_status"),
        ),
    )
    # Дашборд ресепшена: активные заявки отеля по времени.
    op.create_index(
        "ix_requests_hotel_id_status_created_at", "requests", ["hotel_id", "status", "created_at"]
    )
    op.create_index(
        "ix_requests_hotel_id_room_id_created_at",
        "requests",
        ["hotel_id", "room_id", "created_at"],
    )
    # «Мои заявки» у гостя.
    op.create_index(
        "ix_requests_hotel_id_guest_session_id", "requests", ["hotel_id", "guest_session_id"]
    )

    # ── request_events (append-only) ────────────────────────────
    op.create_table(
        "request_events",
        _id(),
        _hotel_id(),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("from_status", request_status, nullable=True),
        sa.Column("to_status", request_status, nullable=True),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("actor_staff_id", sa.Uuid(), nullable=True),
        sa.Column("data", JSONB, server_default=EMPTY_JSONB, nullable=False),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_request_events"),
        _fk_hotel("request_events"),
        _fk_tenant("request_events", "request_id", "requests"),
        _fk_tenant("request_events", "actor_staff_id", "staff_users"),
        sa.CheckConstraint(
            "event_type IN ('created', 'status_changed', 'assigned', 'comment')",
            name=op.f("ck_request_events_event_type"),
        ),
        sa.CheckConstraint(
            "actor_type IN ('guest', 'staff', 'telegram', 'system')",
            name=op.f("ck_request_events_actor_type"),
        ),
        sa.CheckConstraint(
            "event_type <> 'status_changed' OR to_status IS NOT NULL",
            name=op.f("ck_request_events_status_change_has_to_status"),
        ),
        sa.CheckConstraint(
            "actor_type <> 'staff' OR actor_staff_id IS NOT NULL",
            name=op.f("ck_request_events_staff_actor_has_id"),
        ),
        sa.CheckConstraint("jsonb_typeof(data) = 'object'", name=op.f("ck_request_events_data_is_object")),
    )
    op.create_index(
        "ix_request_events_hotel_id_request_id_created_at",
        "request_events",
        ["hotel_id", "request_id", "created_at"],
    )

    # ── telegram_chats ──────────────────────────────────────────
    op.create_table(
        "telegram_chats",
        _id(),
        _hotel_id(),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(255), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=TRUE, nullable=False),
        sa.Column("locale", sa.String(2), server_default="ru", nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_telegram_chats"),
        _fk_hotel("telegram_chats"),
        sa.UniqueConstraint("chat_id", name="uq_telegram_chats_chat_id"),
        sa.CheckConstraint(f"locale IN ({LOCALES})", name=op.f("ck_telegram_chats_locale")),
    )
    op.create_index("ix_telegram_chats_hotel_id", "telegram_chats", ["hotel_id"])

    # ── audit_log (append-only) ─────────────────────────────────
    op.create_table(
        "audit_log",
        _id(),
        _hotel_id(),
        sa.Column("actor_type", sa.String(16), nullable=False),
        sa.Column("actor_staff_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("entity_type", sa.String(32), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("data", JSONB, server_default=EMPTY_JSONB, nullable=False),
        sa.Column("ip", postgresql.INET(), nullable=True),
        sa.Column("user_agent", sa.String(512), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_audit_log"),
        _fk_hotel("audit_log"),
        _fk_tenant("audit_log", "actor_staff_id", "staff_users"),
        sa.CheckConstraint(
            "actor_type IN ('guest', 'staff', 'telegram', 'system')",
            name=op.f("ck_audit_log_actor_type"),
        ),
        sa.CheckConstraint(
            "actor_type <> 'staff' OR actor_staff_id IS NOT NULL",
            name=op.f("ck_audit_log_staff_actor_has_id"),
        ),
        sa.CheckConstraint("jsonb_typeof(data) = 'object'", name=op.f("ck_audit_log_data_is_object")),
    )
    op.create_index("ix_audit_log_hotel_id_created_at", "audit_log", ["hotel_id", "created_at"])
    op.create_index(
        "ix_audit_log_hotel_id_entity_type_entity_id",
        "audit_log",
        ["hotel_id", "entity_type", "entity_id"],
    )


def downgrade() -> None:
    # Индексы удаляются вместе с таблицами. Порядок — обратный зависимостям.
    for table in (
        "audit_log",
        "telegram_chats",
        "request_events",
        "requests",
        "hotel_services",
        "guest_sessions",
        "room_tokens",
        "rooms",
        "staff_users",
        "service_types",
        "hotels",
    ):
        op.drop_table(table)
    bind = op.get_bind()
    postgresql.ENUM(name="staff_role").drop(bind)
    postgresql.ENUM(name="request_status").drop(bind)

"""row-level security, tenant policies, grants, tenant resolver functions

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-18

1. app_current_hotel_id() — текущий тенант из GUC app.hotel_id (NULL, если не задан).
2. ENABLE + FORCE RLS и политика tenant_isolation на каждой тенант-таблице.
   FORCE — RLS действует и на владельца (hotelos_migrator): даже если кто-то
   по ошибке запустит API под мигратором, чужие данные он не увидит.
3. Гранты hotelos_app по принципу минимальных прав (append-only для журналов,
   только SELECT для справочника, на hotels — UPDATE лишь безопасных колонок).
4. SECURITY DEFINER функции поиска тенанта (QR, cookie гостя, slug, Telegram chat).

Роли создаются НЕ здесь, а в app/cli/db_bootstrap.py (объекты кластера + секреты).
Миграция проверяет, что роли существуют и не обходят RLS.

Как в будущем мигрировать данные сразу всех тенантов (backfill): FORCE мешает
владельцу видеть чужие строки — внутри миграции временно
`ALTER TABLE t NO FORCE ROW LEVEL SECURITY`, backfill, `... FORCE ...`.
DDL в PostgreSQL транзакционный, так что окно не выходит за пределы миграции.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP = "hotelos_app"
MIGRATOR = "hotelos_migrator"
RESOLVER = "hotelos_resolver"

# Таблица → колонка тенанта. Тест test_tenant_isolation сверяет этот набор с pg_catalog.
TENANT_TABLES: dict[str, str] = {
    "hotels": "id",
    "staff_users": "hotel_id",
    "rooms": "hotel_id",
    "room_tokens": "hotel_id",
    "guest_sessions": "hotel_id",
    "hotel_services": "hotel_id",
    "requests": "hotel_id",
    "request_events": "hotel_id",
    "telegram_chats": "hotel_id",
    "audit_log": "hotel_id",
}

# Таблицы, которые читают функции-резолверы (без контекста тенанта).
RESOLVER_TABLES = ("hotels", "rooms", "room_tokens", "guest_sessions", "telegram_chats")

RESOLVER_FUNCTIONS = {
    "resolve_room_token(bytea)": """
        CREATE FUNCTION resolve_room_token(p_token_hash bytea)
        RETURNS TABLE (hotel_id uuid, room_id uuid, room_token_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT t.hotel_id, t.room_id, t.id
            FROM public.room_tokens t
            JOIN public.rooms r ON r.hotel_id = t.hotel_id AND r.id = t.room_id
            JOIN public.hotels h ON h.id = t.hotel_id
            WHERE t.token_hash = p_token_hash
              AND t.revoked_at IS NULL
              AND r.is_active
              AND h.is_active
        $$
    """,
    "resolve_guest_session(bytea)": """
        CREATE FUNCTION resolve_guest_session(p_session_hash bytea)
        RETURNS TABLE (hotel_id uuid, guest_session_id uuid, room_id uuid, expires_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT s.hotel_id, s.id, s.room_id, s.expires_at
            FROM public.guest_sessions s
            JOIN public.hotels h ON h.id = s.hotel_id
            WHERE s.session_hash = p_session_hash
              AND s.revoked_at IS NULL
              AND s.expires_at > now()
              AND h.is_active
        $$
    """,
    "resolve_hotel_by_slug(text)": """
        CREATE FUNCTION resolve_hotel_by_slug(p_slug text)
        RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT h.id FROM public.hotels h WHERE h.slug = p_slug AND h.is_active
        $$
    """,
    "resolve_telegram_chat(bigint)": """
        CREATE FUNCTION resolve_telegram_chat(p_chat_id bigint)
        RETURNS TABLE (hotel_id uuid, telegram_chat_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, pg_temp
        AS $$
            SELECT c.hotel_id, c.id
            FROM public.telegram_chats c
            JOIN public.hotels h ON h.id = c.hotel_id
            WHERE c.chat_id = p_chat_id
              AND c.is_active
              AND h.is_active
        $$
    """,
}


def _assert_roles() -> None:
    op.execute(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP}')
               OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{RESOLVER}') THEN
                RAISE EXCEPTION 'roles {APP}/{RESOLVER} not found: run `make db-bootstrap` first';
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_roles
                WHERE rolname IN ('{APP}', '{RESOLVER}') AND (rolsuper OR rolbypassrls)
            ) THEN
                RAISE EXCEPTION 'roles {APP}/{RESOLVER} must be NOSUPERUSER NOBYPASSRLS';
            END IF;
        END
        $$
    """)


def upgrade() -> None:
    _assert_roles()

    # ── 1. Текущий тенант ───────────────────────────────────────
    # NULLIF обязателен: после конца транзакции с SET LOCAL кастомный GUC
    # становится '' (а не NULL), и ''::uuid упал бы с ошибкой.
    # Нет тенанта → NULL → `hotel_id = NULL` ложно → ноль строк (fail closed).
    op.execute("""
        CREATE FUNCTION app_current_hotel_id() RETURNS uuid
        LANGUAGE sql STABLE
        AS $$ SELECT NULLIF(current_setting('app.hotel_id', true), '')::uuid $$
    """)

    # ── 2. RLS ──────────────────────────────────────────────────
    for table, column in TENANT_TABLES.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {table}
                USING ({column} = app_current_hotel_id())
                WITH CHECK ({column} = app_current_hotel_id())
        """)

    for table in RESOLVER_TABLES:
        op.execute(f"GRANT SELECT ON {table} TO {RESOLVER}")
        op.execute(f"""
            CREATE POLICY resolver_lookup ON {table}
                FOR SELECT TO {RESOLVER}
                USING (true)
        """)

    # ── 3. Гранты рантайму ──────────────────────────────────────
    op.execute(f"GRANT SELECT ON service_types TO {APP}")
    # hotels: без INSERT/DELETE (онбординг — операция платформы) и без UPDATE
    # slug/is_active (тенант не может переименовать себя или снять блокировку).
    op.execute(f"GRANT SELECT ON hotels TO {APP}")
    op.execute(
        f"GRANT UPDATE (name, timezone, default_locale, settings, last_request_number, "
        f"updated_at) ON hotels TO {APP}"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        "staff_users, rooms, room_tokens, guest_sessions, hotel_services, requests, "
        f"telegram_chats TO {APP}"
    )
    # Журналы — append-only.
    op.execute(f"GRANT SELECT, INSERT ON request_events, audit_log TO {APP}")

    # ── 4. Резолверы тенанта ────────────────────────────────────
    # Порядок важен: права выдаём, пока владелец — мигратор, затем передаём
    # владение hotelos_resolver. Передача требует у нового владельца CREATE на схеме —
    # выдаём на время и сразу отзываем.
    op.execute(f"GRANT CREATE ON SCHEMA public TO {RESOLVER}")
    for signature, ddl in RESOLVER_FUNCTIONS.items():
        op.execute(ddl)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {APP}")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {RESOLVER}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {RESOLVER}")
    # Права старого владельца при ALTER OWNER переходят новому, поэтому EXECUTE
    # мигратору (seed, админ-скрипты) выдаём уже от имени hotelos_resolver.
    op.execute(f"SET LOCAL ROLE {RESOLVER}")
    for signature in RESOLVER_FUNCTIONS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO {MIGRATOR}")
    op.execute("RESET ROLE")


def downgrade() -> None:
    # Функции принадлежат hotelos_resolver; мигратор — его член с SET (без INHERIT),
    # поэтому удаляем от имени владельца.
    op.execute(f"SET LOCAL ROLE {RESOLVER}")
    for signature in RESOLVER_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.execute("RESET ROLE")

    tables = ", ".join(TENANT_TABLES)
    op.execute(f"REVOKE ALL ON {tables}, service_types FROM {APP}")
    op.execute(f"REVOKE ALL ON {', '.join(RESOLVER_TABLES)} FROM {RESOLVER}")

    for table in RESOLVER_TABLES:
        op.execute(f"DROP POLICY IF EXISTS resolver_lookup ON {table}")
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")

    op.execute("DROP FUNCTION IF EXISTS app_current_hotel_id()")

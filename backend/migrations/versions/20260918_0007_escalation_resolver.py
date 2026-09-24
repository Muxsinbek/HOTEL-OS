"""escalation_candidates(): кросс-тенантный поиск зависших заявок

Revision ID: 0007
Revises: 0006
Create Date: 2026-09-23

Воркер эскалации работает без контекста тенанта: ему нужно найти заявки во ВСЕХ
отелях сразу, а RLS этого не даёт и правильно делает. Тот же приём, что и для QR и
cookie гостя — SECURITY DEFINER-функция, владелец hotelos_resolver, EXECUTE у
hotelos_app. Обходного пути к данным она не открывает: возвращает только пары
(отель, заявка) и уровень эскалации, а дальше воркер работает уже в контексте отеля.

Факт «эскалация была» хранится событием в request_events (append-only), а не флагом
на заявке: перезапуск воркера ничего не теряет и ничего не повторяет.

Состояние hotels.is_active учитывается: заблокированный отель не будят ночью.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP = "hotelos_app"
MIGRATOR = "hotelos_migrator"
RESOLVER = "hotelos_resolver"

SIGNATURE = "escalation_candidates(integer, integer)"

FUNCTION = """
    CREATE FUNCTION escalation_candidates(p_reminder_minutes integer, p_admin_minutes integer)
    RETURNS TABLE (hotel_id uuid, request_id uuid, level text, created_at timestamptz)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog, pg_temp
    AS $$
        SELECT r.hotel_id, r.id, l.level, r.created_at
        FROM public.requests r
        JOIN public.hotels h ON h.id = r.hotel_id AND h.is_active
        CROSS JOIN LATERAL (
            VALUES ('reminder', p_reminder_minutes), ('admin', p_admin_minutes)
        ) AS l(level, minutes)
        WHERE r.status = 'new'
          AND r.created_at < now() - make_interval(mins => l.minutes)
          AND NOT EXISTS (
              SELECT 1
              FROM public.request_events e
              WHERE e.request_id = r.id
                AND e.hotel_id = r.hotel_id
                AND e.event_type = 'comment'
                AND e.data ->> 'escalation' = l.level
          )
        ORDER BY r.created_at
    $$
"""


def upgrade() -> None:
    op.execute(f"GRANT CREATE ON SCHEMA public TO {RESOLVER}")
    op.execute(FUNCTION)
    op.execute(f"REVOKE ALL ON FUNCTION {SIGNATURE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {APP}")
    op.execute(f"ALTER FUNCTION {SIGNATURE} OWNER TO {RESOLVER}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {RESOLVER}")
    # Функция читает requests и request_events — резолверу нужен на них SELECT.
    op.execute(f"SET LOCAL ROLE {RESOLVER}")
    op.execute(f"GRANT EXECUTE ON FUNCTION {SIGNATURE} TO {MIGRATOR}")
    op.execute("RESET ROLE")
    for table in ("requests", "request_events"):
        op.execute(f"GRANT SELECT ON {table} TO {RESOLVER}")
        op.execute(
            f"""
            CREATE POLICY resolver_read ON {table}
                FOR SELECT TO {RESOLVER}
                USING (true)
            """
        )


def downgrade() -> None:
    for table in ("requests", "request_events"):
        op.execute(f"DROP POLICY IF EXISTS resolver_read ON {table}")
        op.execute(f"REVOKE SELECT ON {table} FROM {RESOLVER}")
    op.execute(f"SET LOCAL ROLE {RESOLVER}")
    op.execute(f"DROP FUNCTION IF EXISTS {SIGNATURE}")
    op.execute("RESET ROLE")

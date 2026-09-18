"""staff auth: login lockout columns; audit_log.ip → ip_hash

Revision ID: 0003
Revises: 0002
Create Date: 2026-09-18

RLS и GRANT здесь не нужны, и это не упущение: колонки добавляются в уже
защищённые таблицы. Политика tenant_isolation действует на строки таблицы целиком,
а табличные GRANT (staff_users: SELECT/INSERT/UPDATE/DELETE, audit_log:
SELECT/INSERT) распространяются и на новые колонки. Чек-лист README — про новые
ТАБЛИЦЫ. Это проверяет tests/test_auth_schema.py.

audit_log.ip (inet, сырой IP) заменён на ip_hash (HMAC-SHA256 с SECRET_KEY):
сырой IP в журнале — персональные данные без необходимости. Прод-данных пока
нет, поэтому колонка удаляется без переноса.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "staff_users",
        sa.Column("failed_attempts", sa.SmallInteger(), server_default="0", nullable=False),
    )
    op.add_column(
        "staff_users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True)
    )
    # op.f(): имя уже полное — иначе naming convention метаданных обернёт его
    # повторно (ck_staff_users_ck_staff_users_...).
    op.create_check_constraint(
        op.f("ck_staff_users_failed_attempts_non_negative"), "staff_users", "failed_attempts >= 0"
    )

    op.drop_column("audit_log", "ip")
    op.add_column("audit_log", sa.Column("ip_hash", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("audit_log", "ip_hash")
    op.add_column("audit_log", sa.Column("ip", postgresql.INET(), nullable=True))

    op.drop_constraint(op.f("ck_staff_users_failed_attempts_non_negative"), "staff_users")
    op.drop_column("staff_users", "locked_until")
    op.drop_column("staff_users", "failed_attempts")

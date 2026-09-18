"""staff_users.must_change_password: forced password change after admin-issued passwords

Revision ID: 0004
Revises: 0003
Create Date: 2026-09-18

Флаг ставится при создании сотрудника и при сбросе пароля администратором, снимается
только успешной сменой пароля самим сотрудником. RLS и GRANT не нужны: колонка
в уже защищённой таблице (см. 0003). Существующие сотрудники получают false.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "staff_users",
        sa.Column("must_change_password", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("staff_users", "must_change_password")

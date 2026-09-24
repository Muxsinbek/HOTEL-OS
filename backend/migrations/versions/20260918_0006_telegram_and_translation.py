"""telegram account link + request translation

Revision ID: 0006
Revises: 0005
Create Date: 2026-09-23

Phase 7:
- staff_users.telegram_user_id — привязка аккаунта сотрудника к Telegram (команда
  /me КОД). Уникален в пределах отеля: один человек может работать в двух отелях сети.
- requests.translation — перевод текстовых полей payload на язык отеля, его пишет
  воркер. Колонка, а не событие в request_events: перевод нужен и ленте дашборда,
  и сообщению в Telegram, а тянуть события на каждую карточку ленты дорого.

RLS и GRANT — табличные, новых не нужно (см. 0002).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("staff_users", sa.Column("telegram_user_id", sa.BigInteger(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_staff_users_hotel_id_telegram_user_id"),
        "staff_users",
        ["hotel_id", "telegram_user_id"],
    )
    op.add_column(
        "requests",
        sa.Column("translation", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("requests", "translation")
    op.drop_constraint(
        op.f("uq_staff_users_hotel_id_telegram_user_id"), "staff_users", type_="unique"
    )
    op.drop_column("staff_users", "telegram_user_id")

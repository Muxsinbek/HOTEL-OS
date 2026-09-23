"""requests.idempotency_key: exactly-once request creation from guest devices

Revision ID: 0005
Revises: 0004
Create Date: 2026-09-18

Гость на мобильном интернете жмёт «Заказать такси», запрос уходит, ответ теряется,
клиент повторяет — без идемпотентности это второе такси. Ключ хранится на самой
заявке, а не в Redis: проверка и вставка идут в одной транзакции, поэтому дубль
невозможен даже при падении процесса между коммитом и ответом.

Уникальность — в пределах гостевой сессии (частичный индекс, hotel_id первым).
RLS и GRANT — табличные, новых не нужно (см. 0003).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("requests", sa.Column("idempotency_key", sa.String(64), nullable=True))
    op.create_index(
        "uq_requests_hotel_id_guest_session_id_idempotency_key",
        "requests",
        ["hotel_id", "guest_session_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_requests_hotel_id_guest_session_id_idempotency_key", table_name="requests")
    op.drop_column("requests", "idempotency_key")

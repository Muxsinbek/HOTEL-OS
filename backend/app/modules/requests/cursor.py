"""Курсор истории заявок: пара (created_at, id) в непрозрачной строке.

OFFSET здесь не годится: пока сотрудник листает историю, в отель приходят новые
заявки, нумерация сдвигается и страницы разъезжаются — часть строк показывается
дважды, часть пропадает. Курсор по (created_at, id) от этого не зависит.

Строка непрозрачная нарочно: клиент не должен на неё полагаться, кроме как вернуть
её обратно. Подписывать нечего — в ней нет ничего, чего нет в самой ленте.
"""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime
from uuid import UUID

from app.core.errors import AppError


class InvalidCursor(AppError):
    status_code = 400
    code = "invalid_cursor"
    message = "Pagination cursor is malformed; start from the first page"


def encode_cursor(created_at: datetime, request_id: UUID) -> str:
    raw = f"{created_at.isoformat()}|{request_id}".encode()
    return urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    if not cursor:
        return None
    try:
        raw = urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        created_at, _, request_id = raw.partition("|")
        return datetime.fromisoformat(created_at), UUID(request_id)
    except (ValueError, UnicodeDecodeError) as error:
        raise InvalidCursor() from error

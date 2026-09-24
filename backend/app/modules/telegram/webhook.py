"""Вебхук Telegram: POST /webhooks/telegram/{secret}.

Две проверки секрета, а не одна: путь (его видит только тот, кто ставил вебхук) и
заголовок X-Telegram-Bot-Api-Secret-Token (его добавляет сам Telegram). Обе сверяются
постоянным по времени сравнением; несовпадение — 403 и ничего больше.

Идемпотентность по update_id: Telegram повторяет доставку, пока не получит 200, и
без этого «Выполнено» из группы могло бы отработать дважды. Вторая линия обороны —
сама state machine: повтор того же статуса это no-op без события.

Ответ всегда 200 после первой проверки: ошибка обработки не должна заставлять
Telegram долбить вебхук по кругу — разбираемся по логам и очереди.
"""

import hmac
from typing import Any

import structlog
from fastapi import APIRouter, Header, Request, Response, status

from app.core.config import settings
from app.modules.telegram import link
from app.modules.telegram.api import build_bot_api
from app.modules.telegram.handlers import handle_update

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/webhooks/telegram", tags=["telegram"], include_in_schema=False)

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


def _valid(value: str | None) -> bool:
    expected = settings.telegram_webhook_secret.get_secret_value()
    return bool(expected) and bool(value) and hmac.compare_digest(value or "", expected)


@router.post("/{secret}")
async def telegram_webhook(
    secret: str,
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None, alias=SECRET_HEADER),
) -> Response:
    if not _valid(secret) or not _valid(x_telegram_bot_api_secret_token):
        log.warning("telegram.webhook_rejected", has_header=bool(x_telegram_bot_api_secret_token))
        return Response(status_code=status.HTTP_403_FORBIDDEN)

    try:
        update: dict[str, Any] = await request.json()
    except ValueError:
        return Response(status_code=status.HTTP_400_BAD_REQUEST)

    update_id = update.get("update_id")
    if isinstance(update_id, int) and not await link.remember_update(update_id):
        log.info("telegram.update_repeated", update_id=update_id)
        return Response(status_code=status.HTTP_200_OK)

    try:
        await handle_update(update, build_bot_api())
    except Exception:  # noqa: BLE001 — Telegram не должен ретраить нашу ошибку вечно
        log.exception("telegram.update_failed", update_id=update_id)
    return Response(status_code=status.HTTP_200_OK)

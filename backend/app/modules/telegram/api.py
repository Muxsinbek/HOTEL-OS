"""Клиент Bot API. Наружу — четыре метода, которые нужны заявкам.

Отдельный интерфейс `BotApi` нужен не ради абстракции как таковой: в тестах вместо
сети подставляется список вызовов, иначе проверять воркер и эскалацию было бы нечем.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
import structlog

from app.core.config import settings

log = structlog.get_logger(__name__)


class TelegramError(RuntimeError):
    """Ответ Bot API с ok=false или сетевая ошибка. Повтор решает воркер."""

    def __init__(self, message: str, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class BotApi(Protocol):
    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        reply_to_message_id: int | None = None,
    ) -> int:
        """Отправить сообщение, вернуть message_id."""
        ...

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, *, reply_markup: dict[str, Any] | None
    ) -> None: ...

    async def answer_callback_query(self, callback_id: str, text: str) -> None: ...

    async def get_updates(self, offset: int, long_poll_seconds: int) -> list[dict[str, Any]]:
        """Только для локальной разработки (polling); в проде апдейты идут вебхуком."""
        ...


class HttpBotApi:
    def __init__(self, token: str, base_url: str, timeout: float) -> None:
        self._url = f"{base_url.rstrip('/')}/bot{token}"
        self._timeout = timeout

    async def _call(self, method: str, payload: dict[str, Any]) -> Any:
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(f"{self._url}/{method}", json=payload)
        except httpx.HTTPError as error:
            raise TelegramError(f"{method}: {error}") from error

        body = response.json() if response.content else {}
        if response.is_success and body.get("ok"):
            return body.get("result")
        # 429 и 5xx — «попробуй позже», остальное — наша ошибка, но повтор её не ухудшит.
        retry_after = (body.get("parameters") or {}).get("retry_after")
        raise TelegramError(
            f"{method}: {response.status_code} {body.get('description', '')}".strip(),
            retry_after=retry_after,
        )

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        reply_to_message_id: int | None = None,
    ) -> int:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if reply_to_message_id is not None:
            payload["reply_to_message_id"] = reply_to_message_id
            payload["allow_sending_without_reply"] = True
        result = await self._call("sendMessage", payload)
        return int(result["message_id"])

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, *, reply_markup: dict[str, Any] | None
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._call("editMessageText", payload)

    async def answer_callback_query(self, callback_id: str, text: str) -> None:
        await self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    async def get_updates(self, offset: int, long_poll_seconds: int) -> list[dict[str, Any]]:
        result = await self._call(
            "getUpdates", {"offset": offset, "timeout": long_poll_seconds}
        )
        return list(result or [])


@dataclass
class RecordingBotApi:
    """Бот, который никуда не ходит: пишет вызовы в список.

    Нужен не только тестам — это же поведение включается, когда токена нет в env:
    отель работает по дашборду, а очередь не копит недоставленное.
    """

    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    next_message_id: int = 1000

    async def send_message(
        self,
        chat_id: int,
        text: str,
        *,
        reply_markup: dict[str, Any] | None = None,
        reply_to_message_id: int | None = None,
    ) -> int:
        self.next_message_id += 1
        self.calls.append(
            (
                "send_message",
                {
                    "chat_id": chat_id,
                    "text": text,
                    "reply_markup": reply_markup,
                    "reply_to_message_id": reply_to_message_id,
                },
            )
        )
        return self.next_message_id

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, *, reply_markup: dict[str, Any] | None
    ) -> None:
        self.calls.append(
            (
                "edit_message_text",
                {
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "text": text,
                    "reply_markup": reply_markup,
                },
            )
        )

    async def answer_callback_query(self, callback_id: str, text: str) -> None:
        self.calls.append(("answer_callback_query", {"callback_id": callback_id, "text": text}))

    async def get_updates(self, offset: int, long_poll_seconds: int) -> list[dict[str, Any]]:
        return []


def build_bot_api() -> BotApi:
    token = settings.telegram_bot_token.get_secret_value()
    if not token:
        log.info("telegram.disabled")
        return RecordingBotApi()
    return HttpBotApi(token, settings.telegram_api_url, settings.telegram_send_timeout_seconds)

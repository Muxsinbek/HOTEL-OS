"""Перевод текстовых полей заявки на язык отеля.

Провайдер спрятан за интерфейсом `Translator`: сменить LibreTranslate на что угодно
другое — значит написать новый класс и поменять строку в настройках, не трогая тех,
кто переводит.

Правило одно: перевод — украшение, а не условие доставки. Таймаут 2 секунды, любая
ошибка означает «перевода нет», и заявка уходит в Telegram и в дашборд как есть.
"""

from typing import Any, Protocol

import httpx
import structlog

from app.core.config import settings

log = structlog.get_logger(__name__)

# Поля payload, которые пишет человек и которые стоит переводить. Остальное — коды
# вариантов (enum), числа и время: они и так одинаковы на всех языках.
TRANSLATABLE_FIELDS = ("comment", "message", "description", "destination")


class Translator(Protocol):
    async def translate(self, text: str, *, source: str, target: str) -> str | None:
        """Перевод или None, если перевести не вышло (таймаут, ошибка, нет провайдера)."""
        ...


class NullTranslator:
    """Провайдер по умолчанию: переводов нет и не будет."""

    async def translate(self, text: str, *, source: str, target: str) -> str | None:
        return None


class LibreTranslate:
    """Self-hosted LibreTranslate: POST /translate {q, source, target}."""

    def __init__(self, url: str, api_key: str = "", timeout: float = 2.0) -> None:
        self._url = url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout

    async def translate(self, text: str, *, source: str, target: str) -> str | None:
        payload: dict[str, Any] = {"q": text, "source": source, "target": target, "format": "text"}
        if self._api_key:
            payload["api_key"] = self._api_key
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(f"{self._url}/translate", json=payload)
                response.raise_for_status()
                translated = response.json().get("translatedText")
        except (httpx.HTTPError, ValueError, KeyError):
            log.warning("translate.failed", source=source, target=target, exc_info=True)
            return None
        return translated if isinstance(translated, str) and translated.strip() else None


def build_translator() -> Translator:
    if settings.translator_provider == "libretranslate" and settings.translator_url:
        return LibreTranslate(
            settings.translator_url,
            settings.translator_api_key.get_secret_value(),
            settings.translator_timeout_seconds,
        )
    return NullTranslator()


async def translate_payload(
    translator: Translator, payload: dict[str, Any], *, source: str, target: str
) -> dict[str, Any] | None:
    """Перевод человеческих полей payload или None, если переводить нечего/не вышло.

    Формат результата — {"to": target, "from": source, "fields": {...}} — ложится в
    requests.translation и читается и дашбордом, и сообщением в Telegram.
    """
    if source == target:
        return None
    fields = {
        name: value
        for name in TRANSLATABLE_FIELDS
        if isinstance(value := payload.get(name), str) and value.strip()
    }
    if not fields:
        return None

    translated: dict[str, str] = {}
    for name, value in fields.items():
        result = await translator.translate(value, source=source, target=target)
        if result is not None and result != value:
            translated[name] = result
    return {"from": source, "to": target, "fields": translated} if translated else None

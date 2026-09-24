"""Сообщения бота: заявка словами, а не JSON, и кнопки под текущий статус.

Подписи полей и вариантов берутся из той же form_schema, по которой гость заполнял
форму (x-label, x-enum-labels). Поэтому новая услуга в каталоге приезжает в Telegram
без единой правки здесь — ровно как и в гостевом приложении.
"""

from datetime import datetime
from html import escape
from typing import Any

from app.core.config import settings
from app.modules.requests.models import RequestStatus

Locale = str

STATUS_LABEL: dict[RequestStatus, dict[Locale, str]] = {
    RequestStatus.NEW: {"ru": "Новая", "en": "New", "uz": "Yangi"},
    RequestStatus.ACCEPTED: {"ru": "Принята", "en": "Accepted", "uz": "Qabul qilindi"},
    RequestStatus.IN_PROGRESS: {"ru": "В работе", "en": "In progress", "uz": "Bajarilmoqda"},
    RequestStatus.DONE: {"ru": "Выполнена", "en": "Done", "uz": "Bajarildi"},
    RequestStatus.CANCELLED: {"ru": "Отменена", "en": "Cancelled", "uz": "Bekor qilindi"},
}

TEXT: dict[str, dict[Locale, str]] = {
    "room": {"ru": "Номер", "en": "Room", "uz": "Xona"},
    "request": {"ru": "Заявка", "en": "Request", "uz": "Ariza"},
    "status": {"ru": "Статус", "en": "Status", "uz": "Holat"},
    "assignee": {"ru": "Исполнитель", "en": "Assignee", "uz": "Mas'ul"},
    "translation": {"ru": "перевод", "en": "translation", "uz": "tarjima"},
    "accept": {"ru": "Принял", "en": "Accept", "uz": "Qabul qildim"},
    "done": {"ru": "Выполнено", "en": "Done", "uz": "Bajarildi"},
    "open": {"ru": "Открыть", "en": "Open", "uz": "Ochish"},
    "yes": {"ru": "Да", "en": "Yes", "uz": "Ha"},
    "no": {"ru": "Нет", "en": "No", "uz": "Yo'q"},
    "overdue": {
        "ru": "Не принята {minutes} мин",
        "en": "Unanswered for {minutes} min",
        "uz": "{minutes} daqiqa javobsiz",
    },
    "by_hotel": {
        "ru": "от имени отеля",
        "en": "on behalf of the hotel",
        "uz": "mehmonxona nomidan",
    },
    "feedback_up": {"ru": "Гость доволен", "en": "Guest is happy", "uz": "Mehmon mamnun"},
    "feedback_down": {"ru": "Гость недоволен", "en": "Guest is unhappy", "uz": "Mehmon norozi"},
}


def t(key: str, locale: Locale, **vars: Any) -> str:
    template = TEXT[key].get(locale) or TEXT[key]["en"]
    return template.format(**vars) if vars else template


def pick(value: Any, locale: Locale) -> str:
    """{en, ru, uz} → строка на языке чата."""
    if isinstance(value, dict):
        return str(value.get(locale) or value.get("en") or next(iter(value.values()), ""))
    return str(value)


def _format_value(field: dict[str, Any], value: Any, locale: Locale) -> str:
    labels = field.get("x-enum-labels") or {}
    if isinstance(value, bool):
        return t("yes" if value else "no", locale)
    if isinstance(value, list):
        return ", ".join(pick(labels.get(item, item), locale) for item in value)
    if field.get("enum") and isinstance(value, str):
        return pick(labels.get(value, value), locale)
    if field.get("format") == "date-time" and isinstance(value, str):
        try:
            return datetime.fromisoformat(value).strftime("%d.%m %H:%M")
        except ValueError:
            return value
    return str(value)


def render_payload(
    form_schema: dict[str, Any], payload: dict[str, Any], locale: Locale
) -> list[tuple[str, str, str]]:
    """payload → [(поле, подпись, значение)] в порядке формы. Пустые поля пропускаются.

    Имя поля возвращается вместе со строкой, чтобы рядом с оригиналом можно было
    подставить перевод — он хранится по тем же ключам.
    """
    properties: dict[str, Any] = form_schema.get("properties") or {}
    order: list[str] = form_schema.get("x-order") or list(properties)
    rows: list[tuple[str, str, str]] = []
    for name in [*order, *(key for key in properties if key not in order)]:
        if name not in payload:
            continue
        field = properties.get(name) or {}
        value = _format_value(field, payload[name], locale)
        if not value:
            continue
        rows.append((name, pick(field.get("x-label") or name, locale), value))
    return rows


def request_text(
    *,
    number: int,
    room_number: str,
    service_title: dict[str, Any],
    form_schema: dict[str, Any],
    payload: dict[str, Any],
    translation: dict[str, Any] | None,
    status: RequestStatus,
    created_at: datetime,
    assignee: str | None,
    feedback: str | None,
    locale: Locale,
    overdue_minutes: int | None = None,
) -> str:
    head = (
        f"<b>{escape(t('room', locale))} {escape(room_number)}</b> · "
        f"{escape(pick(service_title, locale))}"
    )
    lines = [
        head,
        f"{escape(t('request', locale))} №{number} · {created_at.strftime('%H:%M')}",
        "",
    ]
    if overdue_minutes is not None:
        lines.insert(1, f"⏰ <b>{escape(t('overdue', locale, minutes=overdue_minutes))}</b>")

    translated = (translation or {}).get("fields") or {}
    for name, label, value in render_payload(form_schema, payload, locale):
        lines.append(f"{escape(label)}: {escape(value)}")
        if name in translated:
            # Оригинал остаётся выше: перевод — подсказка, а не замена слов гостя.
            lines.append(f"    ↳ <i>{escape(str(translated[name]))}</i>")

    lines.append("")
    lines.append(f"{escape(t('status', locale))}: {escape(pick(STATUS_LABEL[status], locale))}")
    if assignee:
        lines.append(f"{escape(t('assignee', locale))}: {escape(assignee)}")
    if feedback == "up":
        lines.append("👍 " + escape(t("feedback_up", locale)))
    elif feedback == "down":
        lines.append("👎 " + escape(t("feedback_down", locale)))
    return "\n".join(lines)


def dashboard_url(slug: str, request_id: str) -> str:
    return f"{settings.frontend_origin.rstrip('/')}/{slug}/app/requests?focus={request_id}"


def keyboard(
    *, request_id: str, status: RequestStatus, slug: str, locale: Locale
) -> dict[str, Any]:
    """Кнопки под текущий статус: закрытую заявку из группы уже не «принять»."""
    row: list[dict[str, Any]] = []
    if status is RequestStatus.NEW:
        row.append({"text": f"✅ {t('accept', locale)}", "callback_data": f"accept:{request_id}"})
    if status in (RequestStatus.NEW, RequestStatus.ACCEPTED, RequestStatus.IN_PROGRESS):
        row.append({"text": f"🏁 {t('done', locale)}", "callback_data": f"done:{request_id}"})
    row.append({"text": f"↗ {t('open', locale)}", "url": dashboard_url(slug, request_id)})
    return {"inline_keyboard": [row]}

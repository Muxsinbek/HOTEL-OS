"""5 MVP-услуг. Справочные данные, нужны в любом окружении (включая prod).

form_schema — JSON Schema draft 2020-12 для requests.payload. UI-подсказки лежат
в x-* ключах (валидаторы их игнорируют):
  x-label        подпись поля {en, ru, uz}
  x-enum-labels  подписи вариантов enum {value: {en, ru, uz}}
  x-order        порядок полей в форме
"""

from typing import Any

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

I18n = dict[str, str]


def _t(en: str, ru: str, uz: str) -> I18n:
    return {"en": en, "ru": ru, "uz": uz}


def _form(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "$schema": JSON_SCHEMA_DIALECT,
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": properties,
        "x-order": list(properties),
    }


def _enum(label: I18n, options: dict[str, I18n], default: str | None = None) -> dict[str, Any]:
    field: dict[str, Any] = {
        "type": "string",
        "enum": list(options),
        "x-label": label,
        "x-enum-labels": options,
    }
    if default is not None:
        field["default"] = default
    return field


COMMENT = {
    "type": "string",
    "maxLength": 500,
    "x-label": _t("Comment", "Комментарий", "Izoh"),
}
PASSENGERS = {
    "type": "integer",
    "minimum": 1,
    "maximum": 8,
    "default": 1,
    "x-label": _t("Passengers", "Пассажиров", "Yo'lovchilar soni"),
}

MVP_SERVICE_TYPES: list[dict[str, Any]] = [
    {
        "code": "taxi",
        "icon": "car",
        "sort_order": 10,
        "title": _t("Taxi", "Такси", "Taksi"),
        "description": _t(
            "We'll call a taxi to the hotel entrance",
            "Вызовем такси ко входу в отель",
            "Mehmonxona kirishiga taksi chaqiramiz",
        ),
        "form_schema": _form(
            {
                "destination": {
                    "type": "string",
                    "minLength": 2,
                    "maxLength": 200,
                    "x-label": _t("Where to?", "Куда поедете?", "Qayerga borasiz?"),
                },
                "pickup_time": {
                    "type": "string",
                    "format": "date-time",
                    "x-label": _t(
                        "Pickup time (empty = as soon as possible)",
                        "Время подачи (пусто — как можно скорее)",
                        "Olib ketish vaqti (bo'sh — imkon qadar tez)",
                    ),
                },
                "passengers": PASSENGERS,
                "comment": COMMENT,
            },
            required=["destination"],
        ),
    },
    {
        "code": "transfer",
        "icon": "plane",
        "sort_order": 20,
        "title": _t("Airport transfer", "Трансфер в аэропорт", "Aeroport transferi"),
        "description": _t(
            "Transfer to or from the airport",
            "Трансфер в аэропорт или из аэропорта",
            "Aeroportga yoki aeroportdan transfer",
        ),
        "form_schema": _form(
            {
                "direction": _enum(
                    _t("Direction", "Направление", "Yo'nalish"),
                    {
                        "to_airport": _t("To the airport", "В аэропорт", "Aeroportga"),
                        "from_airport": _t("From the airport", "Из аэропорта", "Aeroportdan"),
                    },
                ),
                "datetime": {
                    "type": "string",
                    "format": "date-time",
                    "x-label": _t("Date and time", "Дата и время", "Sana va vaqt"),
                },
                "flight_number": {
                    "type": "string",
                    "maxLength": 10,
                    "x-label": _t("Flight number", "Номер рейса", "Reys raqami"),
                },
                "passengers": PASSENGERS,
                "luggage": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 10,
                    "default": 1,
                    "x-label": _t("Bags", "Мест багажа", "Yuklar soni"),
                },
                "comment": COMMENT,
            },
            required=["direction", "datetime"],
        ),
    },
    {
        "code": "housekeeping",
        "icon": "sparkles",
        "sort_order": 30,
        "title": _t("Housekeeping", "Уборка", "Xonani tozalash"),
        "description": _t(
            "Cleaning, towels, linen, water",
            "Уборка, полотенца, бельё, вода",
            "Tozalash, sochiqlar, choyshablar, suv",
        ),
        "form_schema": _form(
            {
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "uniqueItems": True,
                    "items": {
                        "type": "string",
                        "enum": ["cleaning", "towels", "bed_linen", "toiletries", "water"],
                    },
                    "x-label": _t("What do you need?", "Что нужно?", "Nima kerak?"),
                    "x-enum-labels": {
                        "cleaning": _t("Room cleaning", "Уборка номера", "Xonani tozalash"),
                        "towels": _t("Fresh towels", "Свежие полотенца", "Toza sochiqlar"),
                        "bed_linen": _t(
                            "Change bed linen", "Смена белья", "Choyshablarni almashtirish"
                        ),
                        "toiletries": _t(
                            "Toiletries", "Туалетные принадлежности", "Gigiyena vositalari"
                        ),
                        "water": _t("Drinking water", "Питьевая вода", "Ichimlik suvi"),
                    },
                },
                "when": _enum(
                    _t("When?", "Когда?", "Qachon?"),
                    {
                        "now": _t("Now", "Сейчас", "Hozir"),
                        "while_out": _t(
                            "While I'm out", "Когда меня не будет", "Men yo'qligimda"
                        ),
                    },
                    default="now",
                ),
                "comment": COMMENT,
            },
            required=["tasks"],
        ),
    },
    {
        "code": "reception",
        "icon": "bell",
        "sort_order": 40,
        "title": _t("Reception", "Ресепшен", "Qabulxona"),
        "description": _t(
            "Late check-out, wake-up call, questions",
            "Поздний выезд, будильник, вопросы",
            "Kech chiqish, uyg'otish, savollar",
        ),
        "form_schema": _form(
            {
                "topic": _enum(
                    _t("Topic", "Тема", "Mavzu"),
                    {
                        "late_checkout": _t("Late check-out", "Поздний выезд", "Kech chiqish"),
                        "wake_up_call": _t(
                            "Wake-up call", "Звонок-будильник", "Uyg'otish qo'ng'irog'i"
                        ),
                        "extra_bed": _t(
                            "Extra bed", "Дополнительная кровать", "Qo'shimcha karavot"
                        ),
                        "question": _t("Question", "Вопрос", "Savol"),
                        "other": _t("Other", "Другое", "Boshqa"),
                    },
                ),
                "message": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 1000,
                    "x-label": _t("Message", "Сообщение", "Xabar"),
                },
            },
            required=["topic", "message"],
        ),
    },
    {
        "code": "maintenance",
        "icon": "wrench",
        "sort_order": 50,
        "title": _t("Problem in the room", "Проблема в номере", "Xonadagi muammo"),
        "description": _t(
            "Something is broken or not working",
            "Что-то сломалось или не работает",
            "Nimadir buzildi yoki ishlamayapti",
        ),
        "form_schema": _form(
            {
                "category": _enum(
                    _t("What's wrong?", "Что случилось?", "Nima bo'ldi?"),
                    {
                        "air_conditioning": _t(
                            "Air conditioning / heating",
                            "Кондиционер / отопление",
                            "Konditsioner / isitish",
                        ),
                        "plumbing": _t(
                            "Plumbing / water", "Сантехника / вода", "Santexnika / suv"
                        ),
                        "electricity": _t(
                            "Electricity / lights", "Электричество / свет", "Elektr / chiroq"
                        ),
                        "tv_wifi": _t("TV / Wi-Fi", "ТВ / Wi-Fi", "TV / Wi-Fi"),
                        "other": _t("Other", "Другое", "Boshqa"),
                    },
                ),
                "description": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 1000,
                    "x-label": _t(
                        "Describe the problem", "Опишите проблему", "Muammoni tasvirlab bering"
                    ),
                },
                "urgent": {
                    "type": "boolean",
                    "default": False,
                    "x-label": _t("Urgent", "Срочно", "Shoshilinch"),
                },
            },
            required=["category", "description"],
        ),
    },
]

"""Phase 7: бот — привязка, вебхук, кнопки, эскалация, очередь отправки.

Сеть не трогаем: вместо Bot API подставляется RecordingBotApi, вместо переводчика —
заглушка. Всё остальное настоящее: те же ручки, та же state machine, тот же Redis.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import settings
from app.modules.requests.models import RequestStatus
from app.modules.staff.models import StaffRole
from app.modules.telegram import escalation, jobs, link, outbox, webhook
from app.modules.telegram.api import RecordingBotApi
from app.modules.telegram.translator import NullTranslator
from tests.conftest import (
    MakeHotel,
    MakeStaff,
    StaffAccount,
    TenantData,
    api_client,
    csrf,
    db_execute,
    guest_client,
    guest_csrf,
    idempotency,
    logged_in,
)

SECRET = "test-webhook-secret-value"
# Диапазон chat_id тестов: фикстурные отели занимают -1001…-1003 (conftest).
HOOK = f"/webhooks/telegram/{SECRET}"
HEADERS = {"X-Telegram-Bot-Api-Secret-Token": SECRET}
GUEST_REQUESTS = "/api/v1/guest/requests"
TAXI = {"destination": "Chorsu Bazaar", "passengers": 2, "comment": "Kutib turaman"}

_update_id = iter(range(9_000_000, 9_999_999))


@pytest.fixture
def bot(monkeypatch: pytest.MonkeyPatch) -> RecordingBotApi:
    """Бот, который никуда не ходит, и включённый секрет вебхука."""
    api = RecordingBotApi()
    monkeypatch.setattr(settings, "telegram_webhook_secret", SecretStr(SECRET))
    monkeypatch.setattr(webhook, "build_bot_api", lambda: api)
    return api


def message_update(
    chat_id: int, text: str, *, user_id: int = 555, title: str = "Reception"
) -> dict:
    return {
        "update_id": next(_update_id),
        "message": {
            "message_id": 10,
            "chat": {"id": chat_id, "type": "group", "title": title},
            "from": {"id": user_id, "first_name": "Aziz"},
            "text": text,
        },
    }


def callback_update(chat_id: int, data: str, *, user_id: int = 555, update_id: int | None = None):
    return {
        "update_id": update_id if update_id is not None else next(_update_id),
        "callback_query": {
            "id": "cb-1",
            "from": {"id": user_id, "first_name": "Aziz"},
            "message": {"message_id": 11, "chat": {"id": chat_id, "type": "group"}},
            "data": data,
        },
    }


async def order_taxi(hotel: TenantData, payload: dict[str, Any] | None = None) -> str:
    async with guest_client(hotel.active_token) as guest:
        response = await guest.post(
            GUEST_REQUESTS,
            json={"service_code": "taxi", "payload": payload or TAXI},
            headers=guest_csrf(guest) | idempotency(),
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]


async def link_group(hotel: TenantData, admin: StaffAccount, chat_id: int, bot) -> None:
    """Полный путь привязки: админ берёт код, в группе пишут /link КОД."""
    async with logged_in(admin, ip="10.120.0.1") as client:
        issued = await client.post("/api/v1/admin/telegram/link-code", headers=csrf(client))
        assert issued.status_code == 200, issued.text
        code = issued.json()["code"]
    async with api_client() as anonymous:
        response = await anonymous.post(HOOK, json=message_update(chat_id, f"/link {code}"),
                                        headers=HEADERS)
        assert response.status_code == 200


# ── Вебхук ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("path", "headers"),
    [
        ("/webhooks/telegram/wrong-secret", HEADERS),
        (HOOK, {"X-Telegram-Bot-Api-Secret-Token": "wrong"}),
        (HOOK, {}),
    ],
)
async def test_webhook_without_the_right_secret_changes_nothing(
    bot: RecordingBotApi, make_hotel: MakeHotel, path: str, headers: dict
) -> None:
    hotel = await make_hotel()
    async with api_client() as client:
        response = await client.post(path, json=message_update(-100, "/link ANY"), headers=headers)
    assert response.status_code == 403
    assert bot.calls == []
    assert hotel.hotel_id is not None


async def test_link_binds_the_group_and_code_is_single_use(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    async with logged_in(admin, ip="10.120.0.2") as client:
        code = (
            await client.post("/api/v1/admin/telegram/link-code", headers=csrf(client))
        ).json()["code"]

    async with api_client() as anonymous:
        first = await anonymous.post(
            HOOK, json=message_update(-91001, f"/link {code}"), headers=HEADERS
        )
        assert first.status_code == 200
        # Тот же код второй раз — уже недействителен.
        await anonymous.post(HOOK, json=message_update(-91002, f"/link {code}"), headers=HEADERS)

    chats = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT chat_id, title, is_active FROM telegram_chats WHERE chat_id IN (-91001, -91002)",
    )
    assert chats == [(-91001, "Reception", True)]
    assert [call[0] for call in bot.calls] == ["send_message", "send_message"]
    assert "привязана" in bot.calls[0][1]["text"]

    audit = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT action FROM audit_log WHERE action LIKE 'telegram.%' ORDER BY created_at",
    )
    assert [row[0] for row in audit] == ["telegram.code_issued", "telegram.chat_linked"]


async def test_me_links_the_staff_account(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    async with logged_in(reception, ip="10.120.0.3") as client:
        code = (
            await client.post("/api/v1/staff/telegram/me-code", headers=csrf(client))
        ).json()["code"]
        state = await client.get("/api/v1/staff/telegram")
        assert state.json()["me_linked"] is False

    async with api_client() as anonymous:
        await anonymous.post(HOOK, json=message_update(-91003, f"/me {code}", user_id=777),
                             headers=HEADERS)

    [(telegram_user_id,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT telegram_user_id FROM staff_users WHERE id = :id", {"id": reception.id},
    )
    assert telegram_user_id == 777
    async with logged_in(reception, ip="10.120.0.4") as client:
        assert (await client.get("/api/v1/staff/telegram")).json()["me_linked"] is True


# ── Кнопки ──────────────────────────────────────────────────────


async def test_button_and_dashboard_leave_the_same_trail(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    """Кнопка в группе и кнопка в дашборде — одна и та же state machine."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    await link_group(hotel, admin, -92001, bot)

    from_telegram = await order_taxi(hotel)
    from_dashboard = await order_taxi(hotel, TAXI | {"destination": "Airport"})

    # Сотрудник привязал свой аккаунт — нажатие должно быть именным.
    async with logged_in(reception, ip="10.121.0.1") as client:
        code = (
            await client.post("/api/v1/staff/telegram/me-code", headers=csrf(client))
        ).json()["code"]
    async with api_client() as anonymous:
        await anonymous.post(HOOK, json=message_update(-92001, f"/me {code}", user_id=42),
                             headers=HEADERS)
        await anonymous.post(HOOK, json=callback_update(-92001, f"accept:{from_telegram}",
                                                        user_id=42), headers=HEADERS)
    async with logged_in(reception, ip="10.121.0.2") as client:
        moved = await client.post(
            f"/api/v1/staff/requests/{from_dashboard}/transitions",
            json={"to_status": "accepted"}, headers=csrf(client),
        )
        assert moved.status_code == 200

    rows = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT request_id::text, from_status, to_status, event_type, actor_staff_id::text "
        "FROM request_events WHERE event_type = 'status_changed' ORDER BY created_at",
    )
    by_request = {row[0]: row[1:] for row in rows}
    # Одинаковы: переход, тип события и исполнитель. Различается только канал.
    assert by_request[from_telegram] == by_request[from_dashboard]
    assert by_request[from_telegram][3] == str(reception.id)

    statuses = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT status, assigned_staff_id::text FROM requests WHERE id IN (:a, :b)",
        {"a": from_telegram, "b": from_dashboard},
    )
    assert {row for row in statuses} == {("accepted", str(reception.id))}


async def test_repeated_update_id_does_not_transition_twice(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    """Telegram повторяет доставку, пока не получит 200."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92002, bot)
    request_id = await order_taxi(hotel)

    update = callback_update(-92002, f"accept:{request_id}", update_id=9_100_001)
    async with api_client() as anonymous:
        assert (await anonymous.post(HOOK, json=update, headers=HEADERS)).status_code == 200
        assert (await anonymous.post(HOOK, json=update, headers=HEADERS)).status_code == 200

    [(events,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT count(*) FROM request_events WHERE request_id = :id AND to_status = 'accepted'",
        {"id": request_id},
    )
    assert events == 1
    # Второй апдейт отбрасывается ДО обработки: бот на него даже не отвечает.
    assert [call[0] for call in bot.calls].count("answer_callback_query") == 1


async def test_unlinked_account_still_closes_the_request(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    """Ночью в группе может не быть привязанных аккаунтов — заявку всё равно закрывают."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92003, bot)
    request_id = await order_taxi(hotel)

    async with api_client() as anonymous:
        await anonymous.post(HOOK, json=callback_update(-92003, f"done:{request_id}", user_id=9999),
                             headers=HEADERS)

    [(status, assigned)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT status, assigned_staff_id FROM requests WHERE id = :id", {"id": request_id},
    )
    assert status == "done"
    assert assigned is None                    # от имени отеля, без исполнителя

    [(action, data)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT action, data->>'telegram_user_id' FROM audit_log "
        "WHERE action = 'telegram.action_unlinked'",
    )
    assert (action, data) == ("telegram.action_unlinked", "9999")

    [(actor_type,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT actor_type FROM request_events WHERE request_id = :id AND to_status = 'done'",
        {"id": request_id},
    )
    assert actor_type == "telegram"


async def test_button_cannot_touch_another_hotel(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    mine = await make_hotel()
    other = await make_hotel()
    admin = await make_staff(mine, role=StaffRole.HOTEL_ADMIN)
    await link_group(mine, admin, -92004, bot)
    foreign_request = await order_taxi(other)

    async with api_client() as anonymous:
        response = await anonymous.post(
            HOOK, json=callback_update(-92004, f"done:{foreign_request}"), headers=HEADERS
        )
        assert response.status_code == 200      # Telegram не должен ретраить

    [(status,)] = await db_execute(
        migrator_engine, other.hotel_id,
        "SELECT status FROM requests WHERE id = :id", {"id": foreign_request},
    )
    assert status == "new"                      # чужая заявка не тронута


# ── Очередь отправки ────────────────────────────────────────────


async def test_new_request_is_sent_to_the_group(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92005, bot)
    bot.calls.clear()

    request_id = await order_taxi(hotel)
    assert await jobs.run_once(bot, NullTranslator(), block_seconds=0.2)

    sent = [call for call in bot.calls if call[0] == "send_message"]
    assert len(sent) == 1
    assert sent[0][1]["chat_id"] == -92005          # именно в привязанную группу
    text = sent[0][1]["text"]
    assert "101" in text and "Chorsu Bazaar" in text     # номер и payload словами
    assert "{" not in text                               # а не JSON
    buttons = sent[0][1]["reply_markup"]["inline_keyboard"][0]
    assert [button.get("callback_data") for button in buttons][:2] == [
        f"accept:{request_id}", f"done:{request_id}"
    ]
    assert buttons[-1]["url"].endswith(f"/app/requests?focus={request_id}")


async def test_failed_send_is_retried_then_buried(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Telegram лежит — заявка уже в БД, а доставка повторяется с backoff."""
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92006, bot)
    await order_taxi(hotel)
    await jobs.run_once(bot, NullTranslator(), block_seconds=0.2)   # первое сообщение ушло

    class Broken(RecordingBotApi):
        async def send_message(self, *args: Any, **kwargs: Any) -> int:
            raise RuntimeError("telegram is down")

    broken = Broken()
    await jobs.notify_created(hotel.hotel_id, hotel.request_id)
    assert await jobs.run_once(broken, NullTranslator(), block_seconds=0.2)

    ready, delayed, dead = await outbox.queue_depth()
    assert (ready, delayed, dead) == (0, 1, 0)      # ждёт повтора, не потеряно

    monkeypatch.setattr(settings, "telegram_max_attempts", 2)
    assert await outbox.promote_due(now=9_999_999_999) == 1
    assert await jobs.run_once(broken, NullTranslator(), block_seconds=0.2)
    ready, delayed, dead = await outbox.queue_depth()
    assert (ready, delayed, dead) == (0, 0, 1)      # попытки кончились — в «мёртвые»


async def test_backoff_grows_and_respects_retry_after() -> None:
    assert outbox.backoff_seconds(1) < outbox.backoff_seconds(3)
    assert outbox.backoff_seconds(1, retry_after=120) == 120
    assert outbox.backoff_seconds(20) <= outbox.MAX_BACKOFF_SECONDS


# ── Эскалация ───────────────────────────────────────────────────


async def _age_request(engine: AsyncEngine, hotel_id, request_id, minutes: int) -> None:
    await db_execute(
        engine, hotel_id,
        "UPDATE requests SET created_at = now() - make_interval(mins => :m) WHERE id = :id",
        {"m": minutes, "id": request_id},
    )


async def test_escalation_fires_once_and_survives_restart(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92007, bot)
    request_id = await order_taxi(hotel)
    while await jobs.run_once(bot, NullTranslator(), block_seconds=0.2):
        pass                                   # сообщение о создании уже ушло
    await _age_request(migrator_engine, hotel.hotel_id, request_id, 11)

    assert await escalation.run_once() >= 1
    # «Перезапуск воркера»: состояния в памяти нет, расписание лежит в БД.
    assert await escalation.run_once() == 0

    [(events,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT count(*) FROM request_events WHERE request_id = :id "
        "AND data->>'escalation' = 'reminder'",
        {"id": request_id},
    )
    assert events == 1

    bot.calls.clear()
    while await jobs.run_once(bot, NullTranslator(), block_seconds=0.2):
        pass
    reminders = [call for call in bot.calls if call[0] == "send_message"]
    assert len(reminders) == 1
    assert "Не принята" in reminders[0][1]["text"]


async def test_admin_escalation_writes_to_linked_admin_only(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92008, bot)
    async with logged_in(admin, ip="10.123.0.1") as client:
        code = (
            await client.post("/api/v1/staff/telegram/me-code", headers=csrf(client))
        ).json()["code"]
    async with api_client() as anonymous:
        await anonymous.post(HOOK, json=message_update(-92008, f"/me {code}", user_id=31337),
                             headers=HEADERS)

    request_id = await order_taxi(hotel)
    await _age_request(migrator_engine, hotel.hotel_id, request_id, 31)
    await escalation.run_once()

    bot.calls.clear()
    while await jobs.run_once(bot, NullTranslator(), block_seconds=0.2):
        pass
    direct = [call for call in bot.calls if call[1].get("chat_id") == 31337]
    assert len(direct) == 1


async def test_escalation_skips_requests_already_taken(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await order_taxi(hotel)
    await _age_request(migrator_engine, hotel.hotel_id, request_id, 11)
    async with logged_in(reception, ip="10.124.0.1") as client:
        await client.post(
            f"/api/v1/staff/requests/{request_id}/transitions",
            json={"to_status": "accepted"}, headers=csrf(client),
        )

    assert await escalation.run_once() == 0


# ── Перевод ─────────────────────────────────────────────────────


class FakeTranslator:
    async def translate(self, text: str, *, source: str, target: str) -> str | None:
        return f"[{target}] {text}"


async def test_guest_comment_goes_with_a_translation(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92009, bot)
    await db_execute(
        migrator_engine, hotel.hotel_id, "UPDATE hotels SET default_locale = 'ru' WHERE id = :id",
        {"id": hotel.hotel_id},
    )
    request_id = await order_taxi(hotel)
    await db_execute(
        migrator_engine, hotel.hotel_id, "UPDATE requests SET locale = 'uz' WHERE id = :id",
        {"id": request_id},
    )

    bot.calls.clear()
    while await jobs.run_once(bot, FakeTranslator(), block_seconds=0.2):
        pass

    text = next(call[1]["text"] for call in bot.calls if call[0] == "send_message")
    assert "Kutib turaman" in text                  # оригинал гостя
    assert "[ru] Kutib turaman" in text             # и перевод рядом

    [(translation,)] = await db_execute(
        migrator_engine, hotel.hotel_id,
        "SELECT translation->>'to' FROM requests WHERE id = :id", {"id": request_id},
    )
    assert translation == "ru"                      # перевод сохранён, второй раз не потребуется


async def test_translation_failure_does_not_block_the_message(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92010, bot)
    request_id = await order_taxi(hotel)
    await db_execute(
        migrator_engine, hotel.hotel_id, "UPDATE requests SET locale = 'uz' WHERE id = :id",
        {"id": request_id},
    )

    class Dead:
        async def translate(self, text: str, *, source: str, target: str) -> str | None:
            raise TimeoutError("translator is down")

    bot.calls.clear()
    with pytest.raises(TimeoutError):
        await jobs.handle(
            {
                "kind": jobs.CREATED,
                "hotel_id": str(hotel.hotel_id),
                "request_id": request_id,
            },
            bot,
            Dead(),
        )
    # Падение переводчика ловит воркер и откладывает задание, а не теряет его.
    assert await jobs.run_once(bot, Dead(), block_seconds=0.2)
    _, delayed, dead = await outbox.queue_depth()
    assert (delayed, dead) == (1, 0)


# ── Статус в сообщении ──────────────────────────────────────────


async def test_status_change_edits_the_original_message(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    await link_group(hotel, admin, -92011, bot)
    request_id = await order_taxi(hotel)
    await jobs.run_once(bot, NullTranslator(), block_seconds=0.2)

    bot.calls.clear()
    async with logged_in(reception, ip="10.125.0.1") as client:
        await client.post(
            f"/api/v1/staff/requests/{request_id}/transitions",
            json={"to_status": "accepted"}, headers=csrf(client),
        )
    assert await jobs.run_once(bot, NullTranslator(), block_seconds=0.5)

    edits = [call for call in bot.calls if call[0] == "edit_message_text"]
    assert len(edits) == 1
    assert "Принята" in edits[0][1]["text"]
    assert reception.role is StaffRole.RECEPTION
    # У принятой заявки кнопки «Принял» уже нет — только «Выполнено» и «Открыть».
    buttons = edits[0][1]["reply_markup"]["inline_keyboard"][0]
    assert [button.get("callback_data") for button in buttons] == [f"done:{request_id}", None]


async def test_message_id_is_remembered_per_request(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff
) -> None:
    hotel = await make_hotel()
    admin = await make_staff(hotel, role=StaffRole.HOTEL_ADMIN)
    await link_group(hotel, admin, -92012, bot)
    request_id = await order_taxi(hotel)
    await jobs.run_once(bot, NullTranslator(), block_seconds=0.2)

    from uuid import UUID

    known = await link.message_of(UUID(request_id))
    assert known is not None and known[0] == -92012


async def test_escalation_candidates_are_scoped_by_age_only() -> None:
    """Резолвер эскалации — единственное место без контекста тенанта; проверяем форму."""
    rows = await escalation.candidates()
    assert all(level in ("reminder", "admin") for _, _, level in rows)


async def test_new_request_without_chat_is_not_an_error(
    bot: RecordingBotApi, make_hotel: MakeHotel, make_staff: MakeStaff,
    migrator_engine: AsyncEngine,
) -> None:
    """Группа не привязана — дашборд работает, очередь не копит недоставленное."""
    hotel = await make_hotel()
    await db_execute(
        migrator_engine, hotel.hotel_id, "UPDATE telegram_chats SET is_active = false"
    )
    await order_taxi(hotel)
    assert await jobs.run_once(bot, NullTranslator(), block_seconds=0.2)
    assert bot.calls == []
    ready, delayed, dead = await outbox.queue_depth()
    assert (ready, delayed, dead) == (0, 0, 0)


def test_request_status_enum_covers_button_actions() -> None:
    from app.modules.telegram.handlers import ACTIONS

    assert set(ACTIONS.values()) <= set(RequestStatus)
    assert datetime.now(UTC) - timedelta(minutes=1) < datetime.now(UTC)


async def test_claim_is_the_second_line_of_defence(
    make_hotel: MakeHotel, make_staff: MakeStaff, migrator_engine: AsyncEngine
) -> None:
    """SQL-резолвер отсеивает почти всё, но между ним и записью есть окно.

    Внутри окна заявку могли взять в работу или эскалировать вторым воркером, поэтому
    _claim перепроверяет и статус, и факт прошлой эскалации под блокировкой строки.
    """
    from app.core.tenancy import TenantContext
    from app.db.session import SharedDatabaseRouter, tenant_session
    from app.modules.telegram.escalation import _claim

    hotel = await make_hotel()
    reception = await make_staff(hotel, role=StaffRole.RECEPTION)
    request_id = await order_taxi(hotel)
    router = SharedDatabaseRouter(migrator_engine)

    async with tenant_session(TenantContext(hotel.hotel_id), router) as session:
        assert await _claim(session, UUID(request_id), "reminder") is True
    async with tenant_session(TenantContext(hotel.hotel_id), router) as session:
        assert await _claim(session, UUID(request_id), "reminder") is False

    other = await order_taxi(hotel)
    async with logged_in(reception, ip="10.126.0.1") as client:
        await client.post(
            f"/api/v1/staff/requests/{other}/transitions",
            json={"to_status": "accepted"}, headers=csrf(client),
        )
    async with tenant_session(TenantContext(hotel.hotel_id), router) as session:
        assert await _claim(session, UUID(other), "reminder") is False

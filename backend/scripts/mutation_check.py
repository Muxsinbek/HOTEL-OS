"""Проверка тестов «от обратного»: ломаем инвариант в коде → тест обязан упасть.

Запуск: `make mutations` (внутри контейнера api, файлы правятся в смонтированном
каталоге и восстанавливаются после каждой мутации).

Два предохранителя, без которых проверка врёт:

1. **Зелёный прогон до мутации.** «Тест упал» и «тест поймал мутацию» — разные события.
   Опечатка в пути, чужое падение, сломанная фикстура — тоже ненулевой код возврата.
2. **Упал ровно ожидаемый тест.** Мутация в state machine, роняющая тест сериализации,
   — ложный сигнал: свойство никто не проверяет, просто задели соседа. Поэтому каждая
   мутация объявляет, какие тесты должны покраснеть, и множество сравнивается точно.

Добавляя инвариант в код, добавляйте сюда мутацию: список ниже — это опись того,
что тесты действительно стерегут.
"""

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

SERVICE = "app/modules/requests/service.py"
STATE = "app/modules/requests/state.py"
PAYLOAD = "app/modules/requests/payload.py"
REQ_ROUTER = "app/modules/requests/router.py"
GUEST_DEPS = "app/modules/guests/dependencies.py"
GUEST_ROUTER = "app/modules/guests/router.py"
PRINT_JOBS = "app/modules/rooms/print_jobs.py"
CORE_SSE = "app/core/sse.py"
BUS = "app/modules/requests/events.py"
TG_WEBHOOK = "app/modules/telegram/webhook.py"
TG_HANDLERS = "app/modules/telegram/handlers.py"
TG_JOBS = "app/modules/telegram/jobs.py"
TG_SERVICE = "app/modules/telegram/service.py"
TG_ESCALATION = "app/modules/telegram/escalation.py"
ROOMS_ROUTER = "app/modules/rooms/router.py"

FLOW = "tests/test_guest_flow.py"
REQ = "tests/test_requests.py"
ROOMS = "tests/test_admin_rooms.py"
SSE = "tests/test_guest_events.py"
STAFF_SSE = "tests/test_staff_events.py"
TG = "tests/test_telegram.py"


@dataclass(frozen=True, slots=True)
class Mutation:
    name: str
    path: str
    old: str                  # фрагмент кода (должен встречаться ровно один раз)
    new: str                  # чем подменяем
    tests: tuple[str, ...]    # что прогоняем
    expect: tuple[str, ...]   # что обязано упасть — ровно это, без соседей


MUTATIONS: tuple[Mutation, ...] = (
    Mutation(
        "guest list: без фильтра по своей сессии", SERVICE,
        ".where(Request.guest_session_id == guest_session_id)\n"
        "                .order_by(Request.created_at.desc())",
        ".order_by(Request.created_at.desc())",
        (f"{FLOW}::test_guest_sees_only_own_requests",),
        (f"{FLOW}::test_guest_sees_only_own_requests",),
    ),
    Mutation(
        "guest detail: без фильтра по своей сессии", SERVICE,
        # Тот же where есть в set_feedback — берём вместе с join, чтобы попасть в выборку.
        "            .join(ServiceType, ServiceType.id == Request.service_type_id)\n"
        "            .where(Request.id == request_id, "
        "Request.guest_session_id == guest_session_id)",
        "            .join(ServiceType, ServiceType.id == Request.service_type_id)\n"
        "            .where(Request.id == request_id)",
        (f"{FLOW}::test_guest_sees_only_own_requests",),
        (f"{FLOW}::test_guest_sees_only_own_requests",),
    ),
    Mutation(
        "cancel: гость отменяет чужую заявку", SERVICE,
        "    if guest_session_id is not None:      # гость видит только свои заявки\n"
        "        query = query.where(Request.guest_session_id == guest_session_id)",
        "    if guest_session_id is not None:\n        pass",
        (f"{REQ}::test_guest_transition_is_scoped_to_its_own_session",),
        (f"{REQ}::test_guest_transition_is_scoped_to_its_own_session",),
    ),
    Mutation(
        "idempotency: повтор создаёт новую заявку", SERVICE,
        "    if existing is not None:", "    if False:",
        (f"{FLOW}::test_repeat_with_same_key_returns_the_same_request",
         f"{FLOW}::test_parallel_duplicates_create_one_request"),
        (f"{FLOW}::test_repeat_with_same_key_returns_the_same_request",
         f"{FLOW}::test_parallel_duplicates_create_one_request"),
    ),
    Mutation(
        "idempotency: ключ переиспользуется с другими данными", SERVICE,
        "        if existing_code != service_code or request.payload != payload:",
        "        if False:",
        (f"{FLOW}::test_repeat_with_same_key_returns_the_same_request",),
        (f"{FLOW}::test_repeat_with_same_key_returns_the_same_request",),
    ),
    Mutation(
        "idempotency: без блокировки строки сессии (гонка)", SERVICE,
        "        select(GuestSession.id).where(GuestSession.id == guest_session_id)"
        ".with_for_update()",
        "        select(GuestSession.id).where(GuestSession.id == guest_session_id)",
        (f"{FLOW}::test_parallel_duplicates_create_one_request",),
        (f"{FLOW}::test_parallel_duplicates_create_one_request",),
    ),
    Mutation(
        "router: Idempotency-Key необязателен", REQ_ROUTER,
        "    if value is None or not _IDEMPOTENCY_KEY_RE.fullmatch(value):\n"
        "        raise IdempotencyKeyRequired()\n    return value",
        "    return value or 'anything-goes'",
        (f"{FLOW}::test_idempotency_key_is_required",),
        (f"{FLOW}::test_idempotency_key_is_required",),
    ),
    Mutation(
        "state machine: запрещённый переход разрешён", STATE,
        "    if target not in allowed:", "    if False:",
        (f"{REQ}::test_forbidden_transitions", f"{REQ}::test_closed_requests_do_not_reopen",
         f"{FLOW}::test_guest_cancel_rules"),
        (f"{REQ}::test_forbidden_transitions", f"{REQ}::test_closed_requests_do_not_reopen",
         f"{FLOW}::test_guest_cancel_rules"),
    ),
    Mutation(
        "state machine: повтор статуса — ошибка, а не no-op", STATE,
        "    if current == target:\n        return False",
        "    if current == target:\n        return True",
        (f"{REQ}::test_same_status_is_a_noop_not_an_error",
         f"{REQ}::test_repeating_the_same_status_writes_no_event",
         f"{FLOW}::test_guest_cancel_rules"),
        (f"{REQ}::test_same_status_is_a_noop_not_an_error",
         f"{REQ}::test_repeating_the_same_status_writes_no_event",
         f"{FLOW}::test_guest_cancel_rules"),
    ),
    Mutation(
        "state machine: гостю доступны переходы персонала", SERVICE,
        "    table = GUEST_TRANSITIONS if actor_type is ActorType.GUEST else STAFF_TRANSITIONS",
        "    table = STAFF_TRANSITIONS",
        (f"{FLOW}::test_guest_cancel_rules",),
        (f"{FLOW}::test_guest_cancel_rules",),
    ),
    Mutation(
        "исполнитель перебивается каждым следующим статусом", SERVICE,
        "    if assigning and request.assigned_staff_id is None:", "    if assigning:",
        (f"{REQ}::test_accept_assigns_the_first_staff_member",),
        (f"{REQ}::test_accept_assigns_the_first_staff_member",),
    ),
    Mutation(
        "guest CSRF: достаточно совпадения header и cookie", GUEST_DEPS,
        "    if not header or not (matches_cookie & matches_session):",
        "    if not header or not matches_cookie:",
        (f"{FLOW}::test_guest_mutations_need_csrf_and_are_rate_limited",),
        (f"{FLOW}::test_guest_mutations_need_csrf_and_are_rate_limited",),
    ),
    Mutation(
        "payload: date-time без таймзоны принимается", PAYLOAD,
        '    if datetime.fromisoformat(value).tzinfo is None:\n'
        '        raise ValueError("date-time must include a timezone offset")',
        "    datetime.fromisoformat(value)",
        (f"{FLOW}::test_pickup_time_needs_a_timezone",
         f"{REQ}::test_datetime_without_offset_is_rejected"),
        (f"{FLOW}::test_pickup_time_needs_a_timezone",
         f"{REQ}::test_datetime_without_offset_is_rejected"),
    ),
    Mutation(
        "payload: лимит размера снят", PAYLOAD,
        "    if size > MAX_PAYLOAD_BYTES:", "    if False:",
        (f"{REQ}::test_oversized_payload_is_rejected_before_validation",),
        (f"{REQ}::test_oversized_payload_is_rejected_before_validation",),
    ),
    Mutation(
        "печать: токены лежат в Redis как есть", PRINT_JOBS,
        '            plate["token"] = seal(raw.token, aad=_aad(self.id, raw.room_id))',
        '            plate["token"] = raw.token',
        (f"{ROOMS}::test_print_job_tokens_are_encrypted_in_redis",),
        (f"{ROOMS}::test_print_job_tokens_are_encrypted_in_redis",),
    ),
    Mutation(
        "печать: шифротекст не привязан к заданию и номеру", PRINT_JOBS,
        '    return f"qr_print_job:{job_id}:{room_id}"',
        '    return "qr_print_job"',
        (f"{ROOMS}::test_ciphertext_cannot_be_moved_between_print_jobs",),
        (f"{ROOMS}::test_ciphertext_cannot_be_moved_between_print_jobs",),
    ),
    Mutation(
        "печать: окно перепечатки не выключается", PRINT_JOBS,
        "    if not settings.print_reprint_enabled:\n        return False",
        "    if False:\n        return False",
        (f"{ROOMS}::test_reprint_window_can_be_disabled",),
        (f"{ROOMS}::test_reprint_window_can_be_disabled",),
    ),
    Mutation(
        "чекаут: сессии не гасятся", ROOMS_ROUTER,
        "    revoked = await service.revoke_guest_sessions(session, room_id=room.id)",
        "    revoked = 0",
        (f"{ROOMS}::test_checkout_revokes_guest_sessions_but_keeps_qr",
         f"{ROOMS}::test_second_phone_in_the_room_is_not_kicked_out"),
        (f"{ROOMS}::test_checkout_revokes_guest_sessions_but_keeps_qr",
         f"{ROOMS}::test_second_phone_in_the_room_is_not_kicked_out"),
    ),
    Mutation(
        "чекаут: заодно отзывает QR номера", ROOMS_ROUTER,
        "    revoked = await service.revoke_guest_sessions(session, room_id=room.id)",
        "    await service.revoke_active_token(session, room.id)\n"
        "    revoked = await service.revoke_guest_sessions(session, room_id=room.id)",
        (f"{ROOMS}::test_checkout_revokes_guest_sessions_but_keeps_qr",),
        (f"{ROOMS}::test_checkout_revokes_guest_sessions_but_keeps_qr",),
    ),
    Mutation(
        "скан чужого номера продолжает старую сессию", GUEST_ROUTER,
        "            current.hotel_id != match.hotel_id or current.room_id != match.room_id",
        "            False",
        (f"{FLOW}::test_scanning_another_room_starts_new_session",),
        (f"{FLOW}::test_scanning_another_room_starts_new_session",),
    ),
    Mutation(
        "SSE: в поток идут чужие события", GUEST_ROUTER,
        '                elif payload.get("guest_session_id") == str(guest_session_id):',
        "                elif True:",
        (f"{SSE}::test_stream_carries_only_own_requests",),
        (f"{SSE}::test_stream_carries_only_own_requests",),
    ),
    Mutation(
        "SSE: поток переживает выселение гостя", GUEST_ROUTER,
        "                    if not await _session_alive(hotel_id, guest_session_id):",
        "                    if False:",
        (f"{SSE}::test_stream_closes_after_checkout",),
        (f"{SSE}::test_stream_closes_after_checkout",),
    ),
    Mutation(
        "SSE: поток открывается без снимка", GUEST_ROUTER,
        '        yield frame("snapshot", {"requests": snapshot})',
        "        yield PING",
        (f"{SSE}::test_stream_opens_with_a_snapshot",),
        (f"{SSE}::test_stream_opens_with_a_snapshot",),
    ),
    Mutation(
        "SSE: поток отдаётся без no-transform (gzip съедает события)", CORE_SSE,
        '            "Cache-Control": "no-store, no-transform",',
        '            "Cache-Control": "no-store",',
        (f"{SSE}::test_stream_opens_with_a_snapshot",
         f"{STAFF_SSE}::test_snapshot_holds_open_requests_of_own_hotel"),
        (f"{SSE}::test_stream_opens_with_a_snapshot",
         f"{STAFF_SSE}::test_snapshot_holds_open_requests_of_own_hotel"),
    ),
    Mutation(
        "SSE: статусы не публикуются", REQ_ROUTER,
        "        _publish(background, events.STATUS_CHANGED, updated, row[2])",
        "        pass",
        (f"{SSE}::test_status_change_reaches_the_guest",),
        (f"{SSE}::test_status_change_reaches_the_guest",),
    ),
    Mutation(
        "шина: один канал на все отели вместо канала на отель", BUS,
        'CHANNEL = "events:hotel:{hotel_id}"',
        'CHANNEL = "events:hotel"',
        (f"{STAFF_SSE}::test_stream_never_carries_another_hotel",),
        (f"{STAFF_SSE}::test_stream_never_carries_another_hotel",),
    ),
    Mutation(
        "вебхук: секрет не проверяется", TG_WEBHOOK,
        "    if not _valid(secret) or not _valid(x_telegram_bot_api_secret_token):",
        "    if False:",
        (f"{TG}::test_webhook_without_the_right_secret_changes_nothing",),
        (f"{TG}::test_webhook_without_the_right_secret_changes_nothing",),
    ),
    Mutation(
        "вебхук: проверяется только путь, но не заголовок", TG_WEBHOOK,
        "    if not _valid(secret) or not _valid(x_telegram_bot_api_secret_token):",
        "    if not _valid(secret):",
        (f"{TG}::test_webhook_without_the_right_secret_changes_nothing",),
        (f"{TG}::test_webhook_without_the_right_secret_changes_nothing",),
    ),
    Mutation(
        "вебхук: повторный update_id обрабатывается снова", TG_WEBHOOK,
        "    if isinstance(update_id, int) and not await link.remember_update(update_id):",
        "    if False:",
        (f"{TG}::test_repeated_update_id_does_not_transition_twice",),
        (f"{TG}::test_repeated_update_id_does_not_transition_twice",),
    ),
    Mutation(
        "Telegram: кнопка идёт по таблице переходов гостя", TG_HANDLERS,
        "                target=target,\n                actor_type=ActorType.TELEGRAM,",
        "                target=target,\n                actor_type=ActorType.GUEST,",
        (f"{TG}::test_unlinked_account_still_closes_the_request",),
        (f"{TG}::test_unlinked_account_still_closes_the_request",),
    ),
    Mutation(
        "Telegram: нажатие без привязки не пишется в аудит", TG_HANDLERS,
        "        if staff is None:", "        if False:",
        (f"{TG}::test_unlinked_account_still_closes_the_request",),
        (f"{TG}::test_unlinked_account_still_closes_the_request",),
    ),
    Mutation(
        "эскалация: срабатывает повторно (нет проверки прошлой)", TG_ESCALATION,
        "    if already is not None:\n        return False",
        "    if False:\n        return False",
        (f"{TG}::test_escalation_fires_once_and_survives_restart",
         f"{TG}::test_claim_is_the_second_line_of_defence"),
        (f"{TG}::test_claim_is_the_second_line_of_defence",),
    ),
    Mutation(
        "эскалация: будит по заявкам, которые уже взяли", TG_ESCALATION,
        "    if request is None or request.status is not RequestStatus.NEW:",
        "    if request is None:",
        (f"{TG}::test_escalation_skips_requests_already_taken",
         f"{TG}::test_claim_is_the_second_line_of_defence"),
        (f"{TG}::test_claim_is_the_second_line_of_defence",),
    ),
    Mutation(
        "очередь: провалившееся задание теряется вместо повтора", TG_JOBS,
        "        await outbox.defer(job, retry_after=retry_after)",
        "        pass",
        (f"{TG}::test_failed_send_is_retried_then_buried",
         f"{TG}::test_translation_failure_does_not_block_the_message"),
        (f"{TG}::test_failed_send_is_retried_then_buried",
         f"{TG}::test_translation_failure_does_not_block_the_message"),
    ),
    Mutation(
        "перевод: не сохраняется и не попадает в сообщение", TG_JOBS,
        "    translation = await translate_payload(",
        "    return None or await translate_payload(",
        (f"{TG}::test_guest_comment_goes_with_a_translation",),
        (f"{TG}::test_guest_comment_goes_with_a_translation",),
    ),
    Mutation(
        "группа: заявки уходят в самую старую привязку, а не в текущую", TG_SERVICE,
        "            .order_by(TelegramChat.created_at.desc())",
        "            .order_by(TelegramChat.created_at.asc())",
        (f"{TG}::test_new_request_is_sent_to_the_group",),
        (f"{TG}::test_new_request_is_sent_to_the_group",),
    ),
)


def run(tests: tuple[str, ...]) -> tuple[int, set[str]]:
    """Прогон тестов → (код возврата, множество упавших тестов без параметров)."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", *tests, "-q", "--no-header", "--tb=no", "-rf",
         "-p", "no:cacheprovider"],
        cwd=BACKEND, capture_output=True, text=True,
    )
    return result.returncode, {
        _test_id(line) for line in result.stdout.splitlines() if line.startswith("FAILED ")
    }


def _test_id(summary_line: str) -> str:
    """«FAILED tests/x.py::test_y[param] - reason» → «tests/x.py::test_y».

    Параметры отбрасываются: мутацию ловит свойство, а не конкретный набор данных.
    """
    node = summary_line.removeprefix("FAILED ").split(" - ", 1)[0].strip()
    return node[: node.index("[")] if node.endswith("]") and "[" in node else node


def check(mutation: Mutation) -> str | None:
    """None — мутация поймана, иначе причина провала проверки."""
    path = BACKEND / mutation.path
    source = path.read_text(encoding="utf-8")
    found = source.count(mutation.old)
    if found != 1:
        return f"фрагмент кода найден {found} раз — мутация устарела"

    code, _ = run(mutation.tests)
    if code != 0:
        return "тесты не зелёные ДО мутации — результат ничего не значит"

    path.write_text(source.replace(mutation.old, mutation.new), encoding="utf-8")
    try:
        code, failed = run(mutation.tests)
    finally:
        path.write_text(source, encoding="utf-8")

    if code == 0:
        return "НЕ ПОЙМАНА: тесты прошли на сломанном коде"
    expected = set(mutation.expect)
    if failed != expected:
        missing = ", ".join(sorted(expected - failed)) or "—"
        extra = ", ".join(sorted(failed - expected)) or "—"
        return f"упали не те тесты: не упали [{missing}], упали лишние [{extra}]"
    return None


def main() -> int:
    problems: list[str] = []
    for mutation in MUTATIONS:
        problem = check(mutation)
        print(f"{'поймано' if problem is None else 'ПРОВАЛ':>8}  {mutation.name}")
        if problem is not None:
            print(f"          └─ {problem}")
            problems.append(mutation.name)
    print()
    print(
        f"Все мутации пойманы ({len(MUTATIONS)})"
        if not problems
        else f"Проблемы ({len(problems)} из {len(MUTATIONS)}): " + "; ".join(problems)
    )
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

"""Воркер: отправка в Telegram и эскалация зависших заявок.

Отдельный процесс, а не фоновая задача внутри API: рестарт API не должен ронять
очередь на середине отправки, а нагрузку на бота можно масштабировать отдельно.
Состояние — в Redis (очередь) и в БД (факт эскалации), так что перезапуск воркера
ничего не теряет и ничего не повторяет.

Запуск: python -m app.cli.worker
"""

import asyncio
import contextlib
import signal

import structlog

from app.core.config import settings
from app.core.logging import configure_logging
from app.db.redis import redis
from app.db.session import engine
from app.modules.telegram import escalation, jobs
from app.modules.telegram.api import build_bot_api
from app.modules.telegram.translator import build_translator

configure_logging(json_logs=settings.environment != "local")
log = structlog.get_logger(__name__)


async def outbox_loop(stop: asyncio.Event) -> None:
    api, translator = build_bot_api(), build_translator()
    while not stop.is_set():
        try:
            await jobs.run_once(api, translator, block_seconds=1.0)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — воркер не должен умирать от одной задачи
            log.exception("worker.outbox_failed")
            await asyncio.sleep(1.0)


async def escalation_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            queued = await escalation.run_once()
            if queued:
                log.info("worker.escalations", queued=queued)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("worker.escalation_failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=settings.escalation_poll_seconds)


async def polling_loop(stop: asyncio.Event) -> None:
    """getUpdates для локальной разработки: публичный URL для вебхука не нужен.

    Защита от повторной обработки — та же, что у вебхука (link.remember_update):
    offset Telegram теряется при перезапуске, и апдейт может приехать второй раз.
    """
    from app.modules.telegram import link
    from app.modules.telegram.handlers import handle_update

    api = build_bot_api()
    offset = 0
    while not stop.is_set():
        try:
            updates = await api.get_updates(offset=offset, long_poll_seconds=25)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.warning("worker.polling_failed", exc_info=True)
            await asyncio.sleep(3.0)
            continue
        for update in updates:
            offset = max(offset, int(update.get("update_id", 0)) + 1)
            if not await link.remember_update(int(update["update_id"])):
                continue
            try:
                await handle_update(update, api)
            except Exception:  # noqa: BLE001 — один плохой апдейт не роняет цикл
                log.exception("worker.update_failed", update_id=update.get("update_id"))


async def main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    log.info(
        "worker.started",
        telegram=settings.telegram_enabled,
        translator=settings.translator_provider,
    )
    tasks = [asyncio.create_task(outbox_loop(stop)), asyncio.create_task(escalation_loop(stop))]
    if settings.telegram_use_polling and settings.telegram_enabled:
        log.info("worker.polling_mode")
        tasks.append(asyncio.create_task(polling_loop(stop)))
    await stop.wait()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await engine.dispose()
    await redis.aclose()
    log.info("worker.stopped")


if __name__ == "__main__":
    asyncio.run(main())

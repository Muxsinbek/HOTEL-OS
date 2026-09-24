"""Server-Sent Events: общий каркас гостевого и служебного потоков.

Один модуль на оба потока — чтобы заголовки (особенно no-transform) и правила
«снимок → события → heartbeat → плановое закрытие» не разъехались между ними.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi.responses import StreamingResponse

# Тишина дольше — отправляем комментарий: прокси и мобильный NAT режут «зависшее»
# соединение, а вкладка в фоне этого не замечает.
HEARTBEAT_SECONDS = 20.0
# Поток не вечный: клиент переподключается и получает свежий снимок.
MAX_STREAM_SECONDS = 30 * 60

PING = b": ping\n\n"


def frame(event: str, data: dict[str, Any]) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


def stream_response(generator: AsyncIterator[bytes]) -> StreamingResponse:
    return StreamingResponse(
        generator,
        media_type="text/event-stream",
        headers={
            # no-transform обязателен: gzip по пути (nginx, Next-прокси перед фронтом)
            # копит кадры в буфере сжатия — curl поток видит, а браузер молчит.
            "Cache-Control": "no-store, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",     # nginx не должен копить SSE в буфере
        },
    )

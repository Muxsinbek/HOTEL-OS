from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class NoStoreMiddleware:
    """Cache-Control: no-store для ответов с персональными данными.

    Компьютер на ресепшене — общий: профиль сотрудника и данные отеля не должны
    оседать в кеше браузера или промежуточных прокси.
    """

    def __init__(self, app: ASGIApp, prefixes: tuple[str, ...]) -> None:
        self.app = app
        self.prefixes = prefixes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(self.prefixes):
            await self.app(scope, receive, send)
            return

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                # Ручка могла задать более строгое значение — например, SSE добавляет
                # no-transform, чтобы прокси (и Next в нашем случае) не сжимал поток:
                # сжатие копит кадры в буфере, и события приезжают пачкой или никогда.
                if "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, send_with_header)

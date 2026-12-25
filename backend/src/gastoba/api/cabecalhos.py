from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Os três últimos valem para quem fala direto com a API; pelo nginx, os dele os substituem.
CABECALHOS_DE_SEGURANCA = {
    # Dados financeiros não ficam no cache do navegador nem de um proxy.
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class CabecalhosDeSeguranca:
    """Middleware ASGI: põe os cabeçalhos em toda resposta, sem trocar os que a rota definiu."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def enviar(mensagem: Message) -> None:
            if mensagem["type"] == "http.response.start":
                cabecalhos = MutableHeaders(scope=mensagem)
                for nome, valor in CABECALHOS_DE_SEGURANCA.items():
                    cabecalhos.setdefault(nome, valor)
            await send(mensagem)

        await self._app(scope, receive, enviar)

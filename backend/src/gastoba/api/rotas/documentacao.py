"""Documentação da API (contrato OpenAPI, Swagger UI e ReDoc), só para quem entrou."""

import base64
import hashlib
import re
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse

from gastoba.api.dependencias import obter_usuario_atual
from gastoba.domain.usuario import Usuario

roteador = APIRouter()

UsuarioAtual = Annotated[Usuario, Depends(obter_usuario_atual)]

# Relativo, para valer tanto em /docs quanto em /api/docs (atrás do nginx).
_CONTRATO_RELATIVO = "openapi.json"

# Arquivos do CDN em versão fixa e com o hash conferido pelo navegador (SRI): o script roda na
# origem da API, com o cookie da pessoa. Para atualizar, troque a versão e o hash juntos
# (``openssl dgst -sha384 -binary <arquivo> | base64 -w0``).
_CDN = "https://cdn.jsdelivr.net/npm"
_SWAGGER_JS = f"{_CDN}/swagger-ui-dist@5.33.2/swagger-ui-bundle.js"
_SWAGGER_CSS = f"{_CDN}/swagger-ui-dist@5.33.2/swagger-ui.css"
_REDOC_JS = f"{_CDN}/redoc@2.5.4/bundles/redoc.standalone.js"
_HASHES = {
    _SWAGGER_JS: "sha384-gNnUp++d7WqR9OKX4OMoUmV2w0JxEs1uu6NPXgcynGClIX5DOu6ol4Lp+lINyZcJ",
    _SWAGGER_CSS: "sha384-Ov4/wv3j2bmct8cDc5X4ngJZohVPzEmc6uDPH8WeljUxO5vtoykvMEfbu9Vh6RaW",
    _REDOC_JS: "sha384-w447zOpYfw/1Tv/5AK9NfHTlQIqE3RVR6KY62jCyy9zNDgO64cMwGGP1Fj0zJVf5",
}
_SEM_ICONE = "data:,"


def _com_integridade(pagina: HTMLResponse) -> HTMLResponse:
    """Liga cada arquivo externo ao seu hash e só deixa a página executar esses scripts."""
    html = bytes(pagina.body).decode()
    for url, integridade in _HASHES.items():
        html = html.replace(
            f'"{url}"', f'"{url}" integrity="{integridade}" crossorigin="anonymous"'
        )
    embutidos = [
        base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        for script in re.findall(r"<script>(.*?)</script>", html, re.S)
    ]
    externos = [url for url in _HASHES if url in html and url.endswith(".js")]
    scripts = " ".join(externos + [f"'sha256-{h}'" for h in embutidos])
    politica = (
        f"default-src 'none'; script-src {scripts};"
        f" style-src 'unsafe-inline' {_SWAGGER_CSS}; img-src 'self' data:; connect-src 'self';"
        " worker-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )
    return HTMLResponse(html, headers={"Content-Security-Policy": politica})


@roteador.get("/openapi.json", include_in_schema=False)
def contrato_openapi(request: Request, _usuario: UsuarioAtual) -> dict[str, Any]:
    return request.app.openapi()


@roteador.get("/docs", include_in_schema=False)
def documentacao_swagger(request: Request, _usuario: UsuarioAtual) -> HTMLResponse:
    return _com_integridade(
        get_swagger_ui_html(
            openapi_url=_CONTRATO_RELATIVO,
            title=f"{request.app.title} - Swagger UI",
            swagger_js_url=_SWAGGER_JS,
            swagger_css_url=_SWAGGER_CSS,
            swagger_favicon_url=_SEM_ICONE,
        )
    )


@roteador.get("/redoc", include_in_schema=False)
def documentacao_redoc(request: Request, _usuario: UsuarioAtual) -> HTMLResponse:
    return _com_integridade(
        get_redoc_html(
            openapi_url=_CONTRATO_RELATIVO,
            title=f"{request.app.title} - ReDoc",
            redoc_js_url=_REDOC_JS,
            redoc_favicon_url=_SEM_ICONE,
            with_google_fonts=False,
        )
    )

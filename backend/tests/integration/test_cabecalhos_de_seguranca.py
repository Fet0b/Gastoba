import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gastoba.api.cabecalhos import CABECALHOS_DE_SEGURANCA
from gastoba.infrastructure.persistencia.repositorios import RepositorioDeContasSqlAlchemy

FRONTEND = Path(__file__).resolve().parents[3] / "frontend"


def test_atras_do_nginx_cada_cabecalho_sai_uma_vez_so():
    do_nginx = set(
        re.findall(
            r"^add_header (\S+)", (FRONTEND / "nginx-cabecalhos.conf").read_text("utf-8"), re.M
        )
    )
    blocos_da_api = re.findall(
        r"location (?:= )?(/api/\S*) \{(.*?)\n    \}",
        (FRONTEND / "nginx.conf").read_text("utf-8"),
        re.S,
    )

    assert [caminho for caminho, _ in blocos_da_api] == ["/api/"]
    for caminho, bloco in blocos_da_api:
        escondidos = set(re.findall(r"proxy_hide_header (\S+);", bloco))
        assert escondidos == do_nginx & set(CABECALHOS_DE_SEGURANCA), caminho


@pytest.mark.parametrize(
    ("caminho", "cabecalhos", "status"),
    [
        ("/contas", {}, 200),
        ("/health", {}, 200),
        ("/nao-existe", {}, 404),
        ("/contas", {"Authorization": "Bearer invalido"}, 401),
        ("/contas", {"Host": "outro.exemplo"}, 400),
    ],
)
def test_toda_resposta_proibe_cache_e_traz_os_cabecalhos(
    cliente_autenticado, caminho, cabecalhos, status
):
    resposta = cliente_autenticado.get(caminho, headers=cabecalhos)

    assert resposta.status_code == status
    for nome, valor in CABECALHOS_DE_SEGURANCA.items():
        assert resposta.headers.get_list(nome) == [valor]


def test_os_erros_de_validacao_e_de_excesso_de_tentativas_tambem_trazem_os_cabecalhos(cliente):
    invalida = cliente.post("/auth/entrar", json={})
    for _ in range(6):
        bloqueada = cliente.post(
            "/auth/entrar", json={"email": "a@x.com", "senha": "errada-errada"}
        )

    assert (invalida.status_code, bloqueada.status_code) == (422, 429)
    for resposta in (invalida, bloqueada):
        for nome, valor in CABECALHOS_DE_SEGURANCA.items():
            assert resposta.headers.get_list(nome) == [valor]


def test_o_erro_interno_tambem_traz_os_cabecalhos(cliente, autenticar, monkeypatch):
    sessao = autenticar()

    def quebrar(*_):
        raise RuntimeError("falha")

    monkeypatch.setattr(RepositorioDeContasSqlAlchemy, "listar", quebrar)
    sem_relancar = TestClient(
        cliente.app, base_url="http://localhost", raise_server_exceptions=False
    )

    resposta = sem_relancar.get("/contas", headers=sessao)

    assert resposta.status_code == 500
    for nome, valor in CABECALHOS_DE_SEGURANCA.items():
        assert resposta.headers.get_list(nome) == [valor]

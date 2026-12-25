import re
from pathlib import Path

import pytest

from gastoba.api.cabecalhos import CABECALHOS_DE_SEGURANCA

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

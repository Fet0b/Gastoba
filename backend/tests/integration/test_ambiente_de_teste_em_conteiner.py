"""Guardas estáticas das imagens do backend.

Não dependem do Docker: conferem os arquivos.
"""

import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]
DOCKERFILE_DE_PRODUCAO = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
DOCKERFILE_DE_TESTE = (BACKEND / "Dockerfile.teste").read_text(encoding="utf-8")


def _sem_comentarios(texto: str) -> str:
    return "\n".join(re.sub(r"\s#.*$|^#.*$", "", linha) for linha in texto.splitlines())


def test_a_imagem_de_producao_nao_copia_o_pacote_de_teste():
    assert "dados_de_teste" not in DOCKERFILE_DE_PRODUCAO
    assert "dados_de_teste" in DOCKERFILE_DE_TESTE


def test_as_imagens_base_do_teste_sao_as_da_producao_fixadas_por_digest():
    def bases(dockerfile: str) -> list[str]:
        return re.findall(r"^FROM (\S+)", dockerfile, re.M)

    assert bases(DOCKERFILE_DE_TESTE) == bases(DOCKERFILE_DE_PRODUCAO)
    assert all("@sha256:" in base for base in bases(DOCKERFILE_DE_TESTE))


def test_a_imagem_de_teste_roda_sem_privilegios_e_nao_leva_a_variavel_de_teste():
    assert "USER gastoba" in DOCKERFILE_DE_TESTE
    assert "GASTOBA_AMBIENTE_DE_TESTE" not in DOCKERFILE_DE_TESTE  # vem só de quem sobe o teste
    assert "/dados-de-teste" in DOCKERFILE_DE_TESTE


@pytest.mark.parametrize("dockerfile", [DOCKERFILE_DE_PRODUCAO, DOCKERFILE_DE_TESTE])
def test_as_imagens_nao_confiam_no_endereco_que_qualquer_um_informa(dockerfile):
    codigo = _sem_comentarios(dockerfile)
    assert "--proxy-headers" in codigo
    assert "--forwarded-allow-ips" not in codigo
    assert "FORWARDED_ALLOW_IPS" not in codigo


def test_o_compose_repassa_o_proxy_declarado_e_so_confia_no_loopback_sem_ele():
    codigo = _sem_comentarios((BACKEND.parent / "compose.yaml").read_text(encoding="utf-8"))

    assert "FORWARDED_ALLOW_IPS: ${FORWARDED_ALLOW_IPS:-127.0.0.1}" in codigo
    assert re.findall(r'^\s+- "([^"]+:\d+)"', codigo, re.M) == ["127.0.0.1:8000:8000"]

"""Texto que o banco não grava vira 422, nunca erro 500."""

import json
from datetime import date

import pytest

SURROGADO = "\ud800"


def _enviar(cliente, metodo, caminho, corpo):
    return cliente.request(
        metodo,
        caminho,
        content=json.dumps(corpo),
        headers={"Content-Type": "application/json"},
    )


@pytest.mark.parametrize("texto", [SURROGADO, "a\x00b", "a\nb"])
def test_textos_livres_recusam_controle_e_surrogado(cliente_autenticado, texto):
    c = cliente_autenticado
    conta = c.post("/contas", json={"nome": "Carteira"}).json()["id"]
    lancamento = {
        "conta_id": conta,
        "valor": "1.00",
        "descricao": texto,
        "data": date.today().isoformat(),
    }
    recorrencia = {
        "tipo": "ganho",
        "conta_id": conta,
        "valor": "1.00",
        "descricao": texto,
        "dia_do_mes": 1,
        "inicio": date.today().isoformat(),
    }
    for caminho, corpo in [
        ("/contas", {"nome": texto}),
        ("/gastos", {**lancamento, "categoria": "lazer"}),
        ("/ganhos", lancamento),
        ("/recorrencias", recorrencia),
        ("/chaves-de-api", {"nome": texto, "escopo": "leitura"}),
        ("/auth/cadastro", {"nome": texto, "email": "x@x.com", "senha": "senha-de-teste-1"}),
    ]:
        resposta = _enviar(c, "POST", caminho, corpo)
        assert resposta.status_code == 422, (caminho, resposta.text)


def test_emoji_composto_e_espaco_nas_pontas_continuam_aceitos(cliente_autenticado):
    nome = "Família \U0001f468\u200d\U0001f469\u200d\U0001f467"

    resposta = _enviar(cliente_autenticado, "POST", "/contas", {"nome": f" {nome}\n"})

    assert resposta.status_code == 201
    assert resposta.json()["nome"] == nome


def test_senha_com_surrogado_e_recusada_sem_erro_interno(cliente_autenticado):
    c = cliente_autenticado
    senha = "senha-de-teste" + SURROGADO

    entrada = _enviar(c, "POST", "/auth/entrar", {"email": "ana@x.com", "senha": senha})
    corpo = {"senha_atual": "senha-de-teste-1", "senha_nova": senha}
    troca = _enviar(c, "PUT", "/auth/senha", corpo)

    assert entrada.status_code == 401
    assert troca.status_code == 422
    assert troca.json()["erro"]["codigo"] == "senha_invalida"


def test_expiracao_da_chave_no_limite_do_calendario_e_recusada(cliente_autenticado):
    resposta = cliente_autenticado.post(
        "/chaves-de-api",
        json={"nome": "x", "escopo": "leitura", "expira_em": "9999-12-31T23:59:59-23:59"},
    )

    assert resposta.status_code == 422
    assert resposta.json()["erro"]["codigo"] == "expiracao_invalida"

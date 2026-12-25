"""Rotas da importação bancária, com um provedor falso no lugar da Pluggy (Art. VI.4)."""

from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from gastoba.api.app import criar_app
from gastoba.domain.conta import TipoDaConta
from gastoba.domain.dinheiro import Dinheiro
from gastoba.domain.excecoes import ProvedorIndisponivel
from gastoba.domain.portas import ContaExterna, TransacaoExterna
from gastoba.domain.transacao_importada import SentidoDaTransacao
from gastoba.infrastructure.persistencia.banco import criar_engine
from gastoba.infrastructure.persistencia.modelos import Base
from gastoba.infrastructure.seguranca.hasher_de_senha_scrypt import HasherDeSenhaScrypt

DONO = "dono@x.com"
HOJE = date.today()


class ProvedorFalso:
    def __init__(self):
        self.falhar = False
        self.chamadas = 0

    def listar_contas(self, id_do_item):
        self.chamadas += 1
        if self.falhar:
            raise ProvedorIndisponivel("fora do ar")
        return [ContaExterna("c1", "Conta Corrente", Dinheiro(150000))]

    def listar_operacoes_do_investimento(self, id_do_investimento):
        return []

    def listar_investimentos(self, id_do_item):
        return []

    def listar_transacoes(self, id_da_conta, desde):
        return [
            TransacaoExterna(
                "t1", Dinheiro(2590), "Mercado", HOJE, SentidoDaTransacao.SAIDA, "PIX"
            ),
            TransacaoExterna(
                "t2", Dinheiro(500000), "Salário", HOJE, SentidoDaTransacao.ENTRADA, None
            ),
            TransacaoExterna(
                "t3", Dinheiro(1990), "Estorno da loja", HOJE, SentidoDaTransacao.ENTRADA, "ESTORNO"
            ),
            # Descartadas na importação: entram já ignoradas.
            TransacaoExterna(
                "t4",
                Dinheiro(30000),
                "Pagamento recebido",
                HOJE,
                SentidoDaTransacao.ENTRADA,
                "PAGAMENTO_FATURA",
            ),
            TransacaoExterna(
                "t5",
                Dinheiro(10000),
                "Transferência",
                HOJE,
                SentidoDaTransacao.SAIDA,
                "TRANSFERENCIA_MESMA_INSTITUICAO",
            ),
        ]


@pytest.fixture
def configuracoes_com_pluggy(configuracoes_teste):
    return configuracoes_teste.model_copy(
        update={
            "pluggy_client_id": "id",
            "pluggy_client_secret": SecretStr("segredo"),
            "pluggy_item_ids": ["item-1"],
            "pluggy_email_do_dono": DONO,
            "pluggy_intervalo_horas": 0,
        }
    )


@pytest.fixture
def provedor():
    return ProvedorFalso()


@pytest.fixture
def cliente_da_importacao(configuracoes_com_pluggy, provedor):
    # O esquema vem dos modelos (sem migrations), criado antes de subir a app.
    engine = criar_engine(configuracoes_com_pluggy.url_banco)
    Base.metadata.create_all(engine)
    engine.dispose()
    app = criar_app(configuracoes_com_pluggy)
    # scrypt barato nos testes, como na fixture `cliente`.
    app.state.hasher_de_senha = HasherDeSenhaScrypt(n=2, r=1, p=1)
    app.state.provedor_open_finance = provedor
    with TestClient(app, base_url="http://localhost") as cliente:
        yield cliente


@pytest.fixture
def dono(cliente_da_importacao, autenticar_em):
    return autenticar_em(cliente_da_importacao, email=DONO, nome="Dono")


def _sincronizar(cliente, quem):
    resposta = cliente.post("/sincronizacoes", headers=quem)
    assert resposta.status_code == 200
    return resposta.json()


def _caixa(cliente, quem, **parametros):
    return cliente.get("/transacoes-importadas", params=parametros, headers=quem).json()


def _por_id_externo(caixa, descricao):
    return next(t for t in caixa if t["descricao"] == descricao)


def test_sincronizar_traz_a_conta_e_enche_a_caixa_de_entrada(cliente_da_importacao, dono):
    resultado = _sincronizar(cliente_da_importacao, dono)

    assert resultado == {"contas": 1, "transacoes_novas": 3, "falhas": 0}
    contas = cliente_da_importacao.get("/contas", headers=dono).json()
    assert [(c["nome"], c["saldo"], c["origem"], c["tipo"]) for c in contas] == [
        ("Conta Corrente", "1500.00", "open_finance", "corrente")
    ]
    caixa = _caixa(cliente_da_importacao, dono)
    assert len(caixa) == 3
    mercado = _por_id_externo(caixa, "Mercado")
    assert mercado["valor"] == "25.90"
    assert mercado["sentido"] == "saida"
    assert mercado["estado"] == "pendente"
    assert mercado["tipo_de_operacao"] == "PIX"
    assert mercado["sugerir_descarte"] is False
    assert _por_id_externo(caixa, "Estorno da loja")["sugerir_descarte"] is True


def test_transferencia_e_pagamento_de_fatura_entram_ja_ignorados(cliente_da_importacao, dono):
    resultado = _sincronizar(cliente_da_importacao, dono)

    assert resultado["transacoes_novas"] == 3
    pendentes = {t["descricao"] for t in _caixa(cliente_da_importacao, dono)}
    assert pendentes == {"Mercado", "Salário", "Estorno da loja"}
    ignoradas = _caixa(cliente_da_importacao, dono, estado="ignorada")
    assert {t["descricao"] for t in ignoradas} == {"Pagamento recebido", "Transferência"}
    assert {t["estado"] for t in ignoradas} == {"ignorada"}

    assert _sincronizar(cliente_da_importacao, dono)["transacoes_novas"] == 0
    assert len(_caixa(cliente_da_importacao, dono, estado="ignorada")) == 2


def test_sincronizar_de_novo_nao_duplica(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)

    resultado = _sincronizar(cliente_da_importacao, dono)

    assert resultado["transacoes_novas"] == 0
    assert len(_caixa(cliente_da_importacao, dono)) == 3
    assert len(cliente_da_importacao.get("/contas", headers=dono).json()) == 1


def test_falha_do_provedor_e_contada_e_nao_derruba_a_rota(cliente_da_importacao, dono, provedor):
    provedor.falhar = True

    assert _sincronizar(cliente_da_importacao, dono) == {
        "contas": 0,
        "transacoes_novas": 0,
        "falhas": 1,
    }


def test_aceitar_saida_cria_o_gasto_sem_mexer_no_saldo(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    mercado = _por_id_externo(_caixa(cliente_da_importacao, dono), "Mercado")

    resposta = cliente_da_importacao.post(
        f"/transacoes-importadas/{mercado['id']}/aceitar",
        json={"categoria": "conforto", "tags": ["Pix", "mercado"]},
        headers=dono,
    )

    assert resposta.status_code == 201
    assert resposta.json()["tipo"] == "gasto"
    gastos = cliente_da_importacao.get(
        "/gastos",
        params={"inicio": HOJE.isoformat(), "fim": HOJE.isoformat()},
        headers=dono,
    ).json()
    assert [(g["descricao"], g["valor"], g["categoria"], g["origem"]) for g in gastos] == [
        ("Mercado", "25.90", "conforto", "open_finance")
    ]
    assert gastos[0]["tags"] == ["pix", "mercado"]
    assert cliente_da_importacao.get("/contas", headers=dono).json()[0]["saldo"] == "1500.00"
    assert len(_caixa(cliente_da_importacao, dono)) == 2


def test_aceitar_entrada_cria_o_ganho(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    salario = _por_id_externo(_caixa(cliente_da_importacao, dono), "Salário")

    resposta = cliente_da_importacao.post(
        f"/transacoes-importadas/{salario['id']}/aceitar", json={}, headers=dono
    )

    assert resposta.status_code == 201
    assert resposta.json()["tipo"] == "ganho"
    ganhos = cliente_da_importacao.get(
        "/ganhos",
        params={"inicio": HOJE.isoformat(), "fim": HOJE.isoformat()},
        headers=dono,
    ).json()
    assert [(g["descricao"], g["valor"]) for g in ganhos] == [("Salário", "5000.00")]


def test_excluir_o_ganho_aceito_da_caixa_devolve_a_transacao_a_caixa(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    salario = _por_id_externo(_caixa(cliente_da_importacao, dono), "Salário")
    ganho_id = cliente_da_importacao.post(
        f"/transacoes-importadas/{salario['id']}/aceitar", json={}, headers=dono
    ).json()["id"]
    assert salario["id"] not in [t["id"] for t in _caixa(cliente_da_importacao, dono)]

    resposta = cliente_da_importacao.delete(f"/ganhos/{ganho_id}", headers=dono)

    assert resposta.status_code == 204
    volta = _por_id_externo(_caixa(cliente_da_importacao, dono), "Salário")
    assert volta["id"] == salario["id"]
    assert volta["estado"] == "pendente"
    # Decidir de novo funciona e cria um único ganho.
    cliente_da_importacao.post(
        f"/transacoes-importadas/{salario['id']}/aceitar", json={}, headers=dono
    )
    ganhos = cliente_da_importacao.get(
        "/ganhos",
        params={"inicio": HOJE.isoformat(), "fim": HOJE.isoformat()},
        headers=dono,
    ).json()
    assert [g["descricao"] for g in ganhos] == ["Salário"]


def test_aceitar_como_investimento_vira_aporte_e_nao_gasto_nem_ganho(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    caixa = _caixa(cliente_da_importacao, dono)
    mercado = _por_id_externo(caixa, "Mercado")
    salario = _por_id_externo(caixa, "Salário")
    periodo = {"inicio": HOJE.isoformat(), "fim": HOJE.isoformat()}

    aporte = cliente_da_importacao.post(
        f"/transacoes-importadas/{mercado['id']}/aceitar",
        json={"como_investimento": True},
        headers=dono,
    )
    resgate = cliente_da_importacao.post(
        f"/transacoes-importadas/{salario['id']}/aceitar",
        json={"como_investimento": True},
        headers=dono,
    )

    assert (aporte.status_code, aporte.json()["tipo"]) == (201, "aporte")
    assert (resgate.status_code, resgate.json()["tipo"]) == (201, "resgate")
    assert cliente_da_importacao.get("/gastos", params=periodo, headers=dono).json() == []
    assert cliente_da_importacao.get("/ganhos", params=periodo, headers=dono).json() == []
    assert cliente_da_importacao.get("/contas", headers=dono).json()[0]["saldo"] == "1500.00"
    assert len(_caixa(cliente_da_importacao, dono)) == 1


def test_recusa_aporte_com_categoria_de_despesa(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    mercado = _por_id_externo(_caixa(cliente_da_importacao, dono), "Mercado")
    resposta = cliente_da_importacao.post(
        f"/transacoes-importadas/{mercado['id']}/aceitar",
        json={"como_investimento": True, "categoria": "lazer"},
        headers=dono,
    )
    assert resposta.status_code == 422
    assert resposta.json()["erro"]["codigo"] == "transacao_importada_invalida"
    assert mercado["id"] in {t["id"] for t in _caixa(cliente_da_importacao, dono)}


def test_aceitar_saida_sem_categoria_e_entrada_com_categoria_dao_422(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    caixa = _caixa(cliente_da_importacao, dono)
    mercado = _por_id_externo(caixa, "Mercado")
    salario = _por_id_externo(caixa, "Salário")

    sem_categoria = cliente_da_importacao.post(
        f"/transacoes-importadas/{mercado['id']}/aceitar", json={}, headers=dono
    )
    com_categoria = cliente_da_importacao.post(
        f"/transacoes-importadas/{salario['id']}/aceitar",
        json={"categoria": "lazer"},
        headers=dono,
    )

    assert sem_categoria.status_code == 422
    assert sem_categoria.json()["erro"]["codigo"] == "transacao_importada_invalida"
    assert com_categoria.status_code == 422
    assert len(_caixa(cliente_da_importacao, dono)) == 3


def test_ignorar_tira_da_caixa_e_nao_cria_lancamento(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    estorno = _por_id_externo(_caixa(cliente_da_importacao, dono), "Estorno da loja")

    resposta = cliente_da_importacao.post(
        f"/transacoes-importadas/{estorno['id']}/ignorar", headers=dono
    )

    assert resposta.status_code == 204
    assert len(_caixa(cliente_da_importacao, dono)) == 2
    ignoradas = _caixa(cliente_da_importacao, dono, estado="ignorada")
    assert "Estorno da loja" in {t["descricao"] for t in ignoradas}
    ganhos = cliente_da_importacao.get(
        "/ganhos", params={"inicio": "2000-01-01", "fim": "2999-12-31"}, headers=dono
    ).json()
    assert ganhos == []


def test_tratar_duas_vezes_da_409_e_inexistente_da_404(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    mercado = _por_id_externo(_caixa(cliente_da_importacao, dono), "Mercado")
    url = f"/transacoes-importadas/{mercado['id']}/ignorar"
    cliente_da_importacao.post(url, headers=dono)

    de_novo = cliente_da_importacao.post(url, headers=dono)
    aceitar = cliente_da_importacao.post(
        f"/transacoes-importadas/{mercado['id']}/aceitar",
        json={"categoria": "lazer"},
        headers=dono,
    )
    inexistente = cliente_da_importacao.post(
        "/transacoes-importadas/3f2b8a52-1c1e-4a55-9d3e-3a8f1b6c9d10/ignorar", headers=dono
    )

    assert de_novo.status_code == 409
    assert de_novo.json()["erro"]["codigo"] == "transacao_ja_tratada"
    assert aceitar.status_code == 409
    assert inexistente.status_code == 404
    assert inexistente.json()["erro"]["codigo"] == "transacao_importada_nao_encontrada"


def test_restaurar_devolve_a_ignorada_a_caixa_sem_lancamento_nem_saldo(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    estorno = _por_id_externo(_caixa(cliente_da_importacao, dono), "Estorno da loja")
    cliente_da_importacao.post(f"/transacoes-importadas/{estorno['id']}/ignorar", headers=dono)
    saldo_antes = cliente_da_importacao.get("/contas", headers=dono).json()[0]["saldo"]

    resposta = cliente_da_importacao.post(
        f"/transacoes-importadas/{estorno['id']}/restaurar", headers=dono
    )

    assert resposta.status_code == 204
    restaurada = _por_id_externo(_caixa(cliente_da_importacao, dono), "Estorno da loja")
    assert restaurada == {**estorno, "estado": "pendente"}
    ignoradas = _caixa(cliente_da_importacao, dono, estado="ignorada")
    assert "Estorno da loja" not in {t["descricao"] for t in ignoradas}
    periodo = {"inicio": "2000-01-01", "fim": "2999-12-31"}
    assert cliente_da_importacao.get("/ganhos", params=periodo, headers=dono).json() == []
    assert cliente_da_importacao.get("/gastos", params=periodo, headers=dono).json() == []
    movimentos = cliente_da_importacao.get(
        "/movimentos-de-investimento", params=periodo, headers=dono
    ).json()
    assert movimentos == []
    assert cliente_da_importacao.get("/contas", headers=dono).json()[0]["saldo"] == saldo_antes


def test_restaurar_fora_de_ignorada_da_409_e_inexistente_da_404(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    caixa = _caixa(cliente_da_importacao, dono)
    pendente = _por_id_externo(caixa, "Mercado")
    aceita = _por_id_externo(caixa, "Salário")
    cliente_da_importacao.post(
        f"/transacoes-importadas/{aceita['id']}/aceitar", json={}, headers=dono
    )

    da_pendente = cliente_da_importacao.post(
        f"/transacoes-importadas/{pendente['id']}/restaurar", headers=dono
    )
    da_aceita = cliente_da_importacao.post(
        f"/transacoes-importadas/{aceita['id']}/restaurar", headers=dono
    )
    inexistente = cliente_da_importacao.post(
        "/transacoes-importadas/3f2b8a52-1c1e-4a55-9d3e-3a8f1b6c9d10/restaurar", headers=dono
    )

    assert [da_pendente.status_code, da_aceita.status_code] == [409, 409]
    assert {da_pendente.json()["erro"]["codigo"], da_aceita.json()["erro"]["codigo"]} == {
        "transacao_ja_tratada"
    }
    assert inexistente.status_code == 404
    assert inexistente.json()["erro"]["codigo"] == "transacao_importada_nao_encontrada"
    estados = {t["descricao"]: t["estado"] for t in _caixa(cliente_da_importacao, dono)}
    assert estados["Mercado"] == "pendente"
    assert "Salário" not in estados


def test_restaurar_so_para_a_dona_e_nao_alcanca_a_de_outra_pessoa(
    cliente_da_importacao, dono, autenticar_em
):
    outra = autenticar_em(cliente_da_importacao, email="outra@x.com", nome="Outra")
    _sincronizar(cliente_da_importacao, dono)
    estorno = _por_id_externo(_caixa(cliente_da_importacao, dono), "Estorno da loja")
    cliente_da_importacao.post(f"/transacoes-importadas/{estorno['id']}/ignorar", headers=dono)

    resposta = cliente_da_importacao.post(
        f"/transacoes-importadas/{estorno['id']}/restaurar", headers=outra
    )

    assert resposta.status_code == 404
    assert resposta.json()["erro"]["codigo"] == "importacao_desligada"
    ignoradas = _caixa(cliente_da_importacao, dono, estado="ignorada")
    assert "Estorno da loja" in {t["descricao"] for t in ignoradas}


def test_sinaliza_possivel_duplicado_de_lancamento_manual(cliente_da_importacao, dono):
    _sincronizar(cliente_da_importacao, dono)
    conta = cliente_da_importacao.get("/contas", headers=dono).json()[0]["id"]
    cliente_da_importacao.post(
        "/gastos",
        json={
            "conta_id": conta,
            "valor": "25.90",
            "descricao": "Pix mercado",
            "data": HOJE.isoformat(),
            "categoria": "conforto",
            "tags": [],
        },
        headers=dono,
    )

    caixa = _caixa(cliente_da_importacao, dono)

    assert _por_id_externo(caixa, "Mercado")["possivel_duplicado"] is True
    assert _por_id_externo(caixa, "Salário")["possivel_duplicado"] is False
    # Lançar à mão numa conta importada não mexe no saldo, que é o do banco.
    assert cliente_da_importacao.get("/contas", headers=dono).json()[0]["saldo"] == "1500.00"


def test_so_a_dona_ve_o_recurso_as_outras_pessoas_recebem_404(
    cliente_da_importacao, dono, autenticar_em
):
    outra = autenticar_em(cliente_da_importacao, email="outra@x.com", nome="Outra")
    _sincronizar(cliente_da_importacao, dono)
    mercado = _por_id_externo(_caixa(cliente_da_importacao, dono), "Mercado")

    respostas = [
        cliente_da_importacao.get("/transacoes-importadas", headers=outra),
        cliente_da_importacao.post("/sincronizacoes", headers=outra),
        cliente_da_importacao.post(
            f"/transacoes-importadas/{mercado['id']}/aceitar",
            json={"categoria": "lazer"},
            headers=outra,
        ),
        cliente_da_importacao.post(
            f"/transacoes-importadas/{mercado['id']}/ignorar", headers=outra
        ),
    ]

    assert [r.status_code for r in respostas] == [404, 404, 404, 404]
    assert {r.json()["erro"]["codigo"] for r in respostas} == {"importacao_desligada"}
    assert cliente_da_importacao.get("/contas", headers=outra).json() == []


def test_com_a_importacao_desligada_as_rotas_nao_existem_nem_para_a_dona(cliente, autenticar):
    quem = autenticar(email=DONO, nome="Dono")

    resposta = cliente.get("/transacoes-importadas", headers=quem)

    assert resposta.status_code == 404
    assert resposta.json()["erro"]["codigo"] == "importacao_desligada"


def test_eu_informa_se_a_pessoa_e_a_dona_da_importacao(cliente_da_importacao, dono, autenticar_em):
    outra = autenticar_em(cliente_da_importacao, email="outra@x.com", nome="Outra")

    assert cliente_da_importacao.get("/auth/eu", headers=dono).json()["importacao_bancaria"] is True
    assert (
        cliente_da_importacao.get("/auth/eu", headers=outra).json()["importacao_bancaria"] is False
    )

    assert (
        cliente_da_importacao.get("/auth/eu", headers=dono).json().get("gestao_de_investimentos")
        is True
    )
    assert (
        cliente_da_importacao.get("/auth/eu", headers=outra).json().get("gestao_de_investimentos")
        is False
    )


def test_chave_de_leitura_nao_sincroniza_nem_aceita(cliente_da_importacao, dono):
    segredo = cliente_da_importacao.post(
        "/chaves-de-api", json={"nome": "leitura", "escopo": "leitura"}, headers=dono
    ).json()["segredo"]
    chave = {"Authorization": f"Bearer {segredo}"}

    leitura = cliente_da_importacao.get("/transacoes-importadas", headers=chave)
    escrita = cliente_da_importacao.post("/sincronizacoes", headers=chave)

    assert leitura.status_code == 200
    assert escrita.status_code == 403


@pytest.mark.parametrize("descricao,categoria", [("Mercado", "lazer"), ("Salário", None)])
def test_desfaz_classificacao_pela_transacao_com_previa_e_auditoria(
    cliente_da_importacao, dono, descricao, categoria
):
    from sqlalchemy import select

    from gastoba.infrastructure.persistencia.modelos import ReversaoDeClassificacaoModelo

    c = cliente_da_importacao
    _sincronizar(c, dono)
    t = _por_id_externo(_caixa(c, dono), descricao)
    assert (
        c.post(
            f"/transacoes-importadas/{t['id']}/aceitar",
            headers=dono,
            json={"categoria": categoria, "tags": ["exemplo"]},
        ).status_code
        == 201
    )
    url = f"/transacoes-importadas/{t['id']}"
    previa = c.get(url + "/impacto-da-reversao", headers=dono)
    assert previa.status_code == 200
    assert previa.json()["lancamentos_removidos"] == 1
    dados = {"versao_esperada": previa.json()["versao"]}
    assert c.post(url + "/desfazer-classificacao", headers=dono, json=dados).status_code == 200
    assert t["id"] in {item["id"] for item in _caixa(c, dono)}
    assert c.get("/contas", headers=dono).json()[0]["saldo"] == "1500.00"
    assert c.post(url + "/desfazer-classificacao", headers=dono, json=dados).status_code == 409
    with c.app.state.fabrica_de_sessoes() as sessao:
        auditoria = sessao.scalars(select(ReversaoDeClassificacaoModelo)).all()
        assert len(auditoria) == 1
        assert auditoria[0].lancamentos[0]["tags"] == ["exemplo"]


def test_reversao_recusa_previa_obsoleta_e_pessoa_alheia(
    cliente_da_importacao, dono, autenticar_em
):
    c = cliente_da_importacao
    _sincronizar(c, dono)
    t = _por_id_externo(_caixa(c, dono), "Mercado")
    c.post(
        f"/transacoes-importadas/{t['id']}/aceitar",
        headers=dono,
        json={"categoria": "lazer", "tags": []},
    )
    url = f"/transacoes-importadas/{t['id']}/desfazer-classificacao"
    assert c.post(url, headers=dono, json={"versao_esperada": "obsoleta"}).status_code == 409
    outro = autenticar_em(c, email="outra@x.com", nome="Outra")
    assert c.post(url, headers=outro, json={}).status_code == 404


def test_transferencia_pareada_conta_uma_vez_e_reversao_reabre_as_duas_pontas(
    cliente_da_importacao, dono, provedor
):
    from datetime import timedelta

    provedor.listar_contas = lambda _: [
        ContaExterna("c1", "Corrente", Dinheiro(10000)),
        ContaExterna("c2", "Corretora", Dinheiro(30000)),
    ]
    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            "s" if conta_id == "c1" else "e",
            Dinheiro(30000),
            "Entre minhas contas",
            HOJE - timedelta(days=1) if conta_id == "c1" else HOJE,
            SentidoDaTransacao.SAIDA if conta_id == "c1" else SentidoDaTransacao.ENTRADA,
        )
    ]
    c = cliente_da_importacao
    _sincronizar(c, dono)
    contas = c.get("/contas", headers=dono).json()
    corrente = next(x for x in contas if x["nome"] == "Corrente")
    inv = next(x for x in contas if x["nome"] == "Corretora")
    assert (
        c.put(
            f"/contas/{corrente['id']}/papel", json={"papel": "corrente"}, headers=dono
        ).status_code
        == 200
    )
    assert (
        c.put(
            f"/contas/{inv['id']}/papel", json={"papel": "investimento"}, headers=dono
        ).status_code
        == 200
    )
    caixa = _caixa(c, dono)
    saida = next(t for t in caixa if t["sentido"] == "saida")
    entrada = next(t for t in caixa if t["sentido"] == "entrada")
    resposta = c.post(
        f"/transacoes-importadas/{saida['id']}/aceitar-como-transferencia",
        json={
            "conta_contraparte_id": inv["id"],
            "par_transacao_id": entrada["id"],
        },
        headers=dono,
    )
    assert resposta.status_code == 200
    assert resposta.json()["aporte_liquido"] == "300.00"
    assert resposta.json()["data"] == HOJE.isoformat()
    c.put("/metas/liberdade_financeira", headers=dono, json={"percentual": 25})
    metas = c.get("/metas/progresso", params={"mes": HOJE.strftime("%Y-%m")}, headers=dono).json()
    assert metas["metas"][0]["gasto"] == "0.00"
    url = f"/transacoes-importadas/{entrada['id']}"
    previa = c.get(url + "/impacto-da-reversao", headers=dono).json()
    assert previa["transacoes_reabertas"] == 2
    assert (
        c.post(
            url + "/desfazer-classificacao",
            headers=dono,
            json={"versao_esperada": previa["versao"]},
        ).status_code
        == 200
    )
    assert {t["id"] for t in _caixa(c, dono)} == {saida["id"], entrada["id"]}
    metas = c.get("/metas/progresso", params={"mes": HOJE.strftime("%Y-%m")}, headers=dono).json()
    assert metas["metas"][0]["gasto"] == "0.00"


def test_regressao_liq_bolsa_taxas_e_lazer(cliente_da_importacao, dono, provedor):
    from uuid import UUID

    from gastoba.domain.portas import InvestimentoExterno
    from gastoba.infrastructure.persistencia.unidade_de_trabalho import UnidadeDeTrabalhoSqlAlchemy

    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            str(i), Dinheiro(valor), texto, date(2026, 11, 4), SentidoDaTransacao.SAIDA
        )
        for i, valor, texto in [
            (1, 278930, "LIQ BOLSA - VISTA BRUTO - PREGÃO: 03/11/2026 - EXEC.: 85 - S 46780"),
            (2, 62, "LIQ BOLSA - VISTA TX CCP/EMOL/TTA B3"),
            (3, 13, "LIQ BOLSA - VISTA TX CCP/EMOL/TTA B3"),
            (4, 7, "LIQ BOLSA - VISTA TX CCP/EMOL/TTA B3"),
            (5, 3200, "Lazer real"),
        ]
    ]
    c = cliente_da_importacao
    _sincronizar(c, dono)
    pessoa = UUID(c.get("/auth/eu", headers=dono).json()["id"])
    with UnidadeDeTrabalhoSqlAlchemy(c.app.state.fabrica_de_sessoes) as u:
        u.investimentos.salvar_posicao(
            pessoa,
            InvestimentoExterno("acao", "Ação fictícia", "EQUITY", None, Dinheiro(278930), "{}"),
        )
        inv = u.investimentos.listar_posicoes(pessoa)[0]
        u.commit()
    caixa = _caixa(c, dono)
    compra = next(t for t in caixa if t["valor"] == "2789.30")
    aceite = c.post(
        f"/transacoes-importadas/{compra['id']}/aceitar",
        headers=dono,
        json={
            "como_investimento": True,
            "investimento_id": str(inv.id),
            "destinacoes": [{"tag": "patrimonio", "percentual": 100}],
        },
    )
    assert aceite.status_code == 201
    for t in caixa:
        if t["valor"] in ("0.62", "0.13", "0.07"):
            r = c.post(
                f"/transacoes-importadas/{t['id']}/aceitar",
                headers=dono,
                json={
                    "como_investimento": True,
                    "tipo_de_movimento": "custo",
                    "investimento_id": str(inv.id),
                    "movimento_relacionado_id": aceite.json()["id"],
                },
            )
            assert r.status_code == 201 and r.json()["tipo"] == "custo"
        elif t["valor"] == "32.00":
            assert (
                c.post(
                    f"/transacoes-importadas/{t['id']}/aceitar",
                    headers=dono,
                    json={"categoria": "lazer"},
                ).status_code
                == 201
            )
    c.put("/metas/lazer", headers=dono, json={"percentual": 19})
    c.put("/metas/liberdade_financeira", headers=dono, json={"percentual": 25})
    metas = c.get("/metas/progresso?mes=2026-11", headers=dono).json()["metas"]
    assert {m["categoria"]: m["gasto"] for m in metas} == {
        "lazer": "32.00",
        "liberdade_financeira": "2789.30",
    }
    posicao = c.get("/investimentos", headers=dono).json()[0]
    # T075: sem dado da instituição e sem operações, não há estimativa pelos aportes.
    assert posicao["valor_aplicado"] is None
    assert posicao["rendimento"] is None


def test_aceitar_como_transferencia_sem_par_da_422_e_inexistente_da_404(
    cliente_da_importacao, dono
):
    _sincronizar(cliente_da_importacao, dono)
    mercado = _por_id_externo(_caixa(cliente_da_importacao, dono), "Mercado")

    sem_par = cliente_da_importacao.post(
        f"/transacoes-importadas/{mercado['id']}/aceitar-como-transferencia", headers=dono
    )
    inexistente = cliente_da_importacao.post(
        f"/transacoes-importadas/{uuid4()}/aceitar-como-transferencia",
        headers=dono,
        json={"conta_contraparte_id": str(uuid4())},
    )

    assert sem_par.status_code == 422
    assert sem_par.json()["erro"]["codigo"] == "requisicao_invalida"
    assert inexistente.status_code == 404
    assert "par_sugerido_id" in _caixa(cliente_da_importacao, dono)[0]
    assert len(_caixa(cliente_da_importacao, dono)) == 3


def test_ignorar_com_motivo_filtrar_e_restaurar_sem_lancamentos(cliente_da_importacao, dono):
    c = cliente_da_importacao
    _sincronizar(c, dono)
    t = _por_id_externo(_caixa(c, dono), "Mercado")
    saldo_antes = c.get("/contas", headers=dono).json()
    assert (
        c.post(
            f"/transacoes-importadas/{t['id']}/ignorar", headers=dono, json={"motivo": "invalido"}
        ).status_code
        == 422
    )
    assert (
        c.post(
            f"/transacoes-importadas/{t['id']}/ignorar",
            headers=dono,
            json={"motivo": "transferencia_entre_contas"},
        ).status_code
        == 204
    )
    filtradas = _caixa(c, dono, estado="ignorada", motivo="transferencia_entre_contas")
    assert [x["id"] for x in filtradas] == [t["id"]]
    assert filtradas[0]["motivo_ignorada"] == "transferencia_entre_contas"
    assert c.post(f"/transacoes-importadas/{t['id']}/restaurar", headers=dono).status_code == 204
    assert _por_id_externo(_caixa(c, dono), "Mercado")["motivo_ignorada"] is None
    assert _caixa(c, dono, estado="ignorada", motivo="transferencia_entre_contas") == []
    assert c.get("/contas", headers=dono).json() == saldo_antes
    assert (
        c.get("/gastos", headers=dono, params={"inicio": "2000-01-01", "fim": "2999-12-31"}).json()
        == []
    )
    assert (
        c.get("/ganhos", headers=dono, params={"inicio": "2000-01-01", "fim": "2999-12-31"}).json()
        == []
    )


def _semear_vencimento_sem_caixinhas(cliente, quem):
    """Resgate e imposto de um título sem caixinhas, direto no banco (a Pluggy falsa não traz)."""
    from uuid import UUID

    from gastoba.domain.portas import InvestimentoExterno
    from gastoba.domain.transacao_importada import TransacaoImportada
    from gastoba.infrastructure.persistencia.unidade_de_trabalho import (
        UnidadeDeTrabalhoSqlAlchemy,
    )

    pessoa = UUID(cliente.get("/auth/eu", headers=quem).json()["id"])
    conta = cliente.get("/contas", headers=quem).json()[0]
    resgate = TransacaoImportada(
        UUID(conta["id"]), "r1", HOJE, "Vencimento CDB", Dinheiro(12000), SentidoDaTransacao.ENTRADA
    )
    imposto = TransacaoImportada(
        UUID(conta["id"]), "i1", HOJE, "IRRF CDB", Dinheiro(300), SentidoDaTransacao.SAIDA
    )
    with UnidadeDeTrabalhoSqlAlchemy(cliente.app.state.fabrica_de_sessoes) as u:
        u.investimentos.salvar_posicao(
            pessoa,
            InvestimentoExterno("cdb", "CDB fictício", "FIXED_INCOME", "CDB", Dinheiro(5000), "{}"),
        )
        u.transacoes_importadas.adicionar_se_nova(resgate)
        u.transacoes_importadas.adicionar_se_nova(imposto)
        posicao = u.investimentos.listar_posicoes(pessoa)[0]
        u.commit()
    return str(resgate.id), str(imposto.id), str(posicao.id)


def test_vencimento_de_posicao_sem_caixinhas_se_trata_inteiro_pela_caixa(
    cliente_da_importacao, dono
):
    c = cliente_da_importacao
    _sincronizar(c, dono)
    resgate, imposto, posicao = _semear_vencimento_sem_caixinhas(c, dono)

    r = c.post(
        f"/transacoes-importadas/{resgate}/aceitar",
        json={"como_investimento": True, "investimento_id": posicao},
        headers=dono,
    )
    assert r.status_code == 201, r.text
    movimento_id = r.json()["id"]
    r = c.post(
        f"/transacoes-importadas/{imposto}/aceitar",
        json={
            "como_investimento": True,
            "investimento_id": posicao,
            "tipo_de_movimento": "imposto",
            "movimento_relacionado_id": movimento_id,
        },
        headers=dono,
    )
    assert r.status_code == 201, r.text
    ids = {t["id"] for t in _caixa(c, dono)}
    assert resgate not in ids and imposto not in ids


def test_resgate_sem_caixinhas_de_outra_pessoa_responde_como_inexistente(
    cliente_da_importacao, dono, autenticar_em
):
    c = cliente_da_importacao
    _sincronizar(c, dono)
    resgate, _, posicao = _semear_vencimento_sem_caixinhas(c, dono)
    outro = autenticar_em(c, email="outro-vencimento@x.com", nome="Outro")

    r = c.post(
        f"/transacoes-importadas/{resgate}/aceitar",
        json={"como_investimento": True, "investimento_id": posicao},
        headers=outro,
    )

    assert r.status_code == 404


def test_caixa_sugere_completar_a_transferencia_com_uma_ponta_so_para_a_dona(
    cliente_da_importacao, dono, provedor, autenticar_em
):
    from datetime import timedelta

    provedor.listar_contas = lambda _: [
        ContaExterna("c1", "Corrente", Dinheiro(10000)),
        ContaExterna("c2", "Corretora", Dinheiro(30000)),
    ]
    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            "s" if conta_id == "c1" else "e",
            Dinheiro(30000),
            "Entre minhas contas",
            HOJE - timedelta(days=1) if conta_id == "c1" else HOJE,
            SentidoDaTransacao.SAIDA if conta_id == "c1" else SentidoDaTransacao.ENTRADA,
        )
    ]
    c = cliente_da_importacao
    _sincronizar(c, dono)
    contas = c.get("/contas", headers=dono).json()
    corrente = next(x for x in contas if x["nome"] == "Corrente")
    inv = next(x for x in contas if x["nome"] == "Corretora")
    for conta, papel in ((corrente, "corrente"), (inv, "investimento")):
        assert (
            c.put(f"/contas/{conta['id']}/papel", json={"papel": papel}, headers=dono).status_code
            == 200
        )
    caixa = _caixa(c, dono)
    saida = next(t for t in caixa if t["sentido"] == "saida")
    entrada = next(t for t in caixa if t["sentido"] == "entrada")
    assert entrada["transferencia_sugerida_id"] is None
    classificada = c.post(
        f"/transacoes-importadas/{saida['id']}/aceitar-como-transferencia",
        json={"conta_contraparte_id": inv["id"]},
        headers=dono,
    )
    assert classificada.status_code == 200, classificada.text
    (pendente,) = _caixa(c, dono)
    assert pendente["id"] == entrada["id"]
    assert pendente["transferencia_sugerida_id"] == classificada.json()["id"]
    outra = autenticar_em(c, email="outra@x.com", nome="Outra")
    assert c.get("/transacoes-importadas", headers=outra).status_code == 404


def _com_espelhos(provedor):
    """Depósito, aplicação e resgate automáticos e uma emissão de CDB na conta investimentos."""
    espelho = "TRANSFERENCIA_MESMA_INSTITUICAO"
    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            "e1",
            Dinheiro(10000),
            "CONTA REMUNERADA - APLICAÇÃO AUTOMÁTICA",
            HOJE,
            SentidoDaTransacao.SAIDA,
            espelho,
        ),
        TransacaoExterna(
            "e2",
            Dinheiro(7000),
            "CONTA REMUNERADA - RESGATE APLICAÇÃO",
            HOJE,
            SentidoDaTransacao.ENTRADA,
            "RESGATE_APLIC_FINANCEIRA",
        ),
        TransacaoExterna(
            "e3",
            Dinheiro(7000),
            "EMISSAO - CDB BANCO FICTICIO",
            HOJE,
            SentidoDaTransacao.SAIDA,
            "RESGATE_APLIC_FINANCEIRA",
        ),
        TransacaoExterna("e4", Dinheiro(2590), "Mercado", HOJE, SentidoDaTransacao.SAIDA, "PIX"),
    ]


def test_espelho_entra_ignorado_com_motivo_e_fora_das_novas(cliente_da_importacao, dono, provedor):
    _com_espelhos(provedor)
    c = cliente_da_importacao

    assert _sincronizar(c, dono)["transacoes_novas"] == 2

    assert {t["descricao"] for t in _caixa(c, dono)} == {"EMISSAO - CDB BANCO FICTICIO", "Mercado"}
    ignoradas = _caixa(c, dono, estado="ignorada", motivo="movimento_interno_da_conta")
    assert len(ignoradas) == 2
    assert {t["motivo_ignorada"] for t in ignoradas} == {"movimento_interno_da_conta"}
    assert {t["estado"] for t in ignoradas} == {"ignorada"}


def test_espelho_ignorado_recusa_aceitar_e_dividir_e_pode_ser_restaurado(
    cliente_da_importacao, dono, provedor
):
    _com_espelhos(provedor)
    c = cliente_da_importacao
    _sincronizar(c, dono)
    espelho = _caixa(c, dono, estado="ignorada")[0]["id"]

    aceitar = c.post(
        f"/transacoes-importadas/{espelho}/aceitar", json={"categoria": "lazer"}, headers=dono
    )
    dividir = c.post(
        f"/transacoes-importadas/{espelho}/dividir",
        json={
            "partes": [
                {"categoria": "lazer", "tags": [], "percentual": 50},
                {"categoria": "conforto", "tags": [], "percentual": 50},
            ]
        },
        headers=dono,
    )

    for resposta in (aceitar, dividir):
        assert resposta.status_code == 409
        assert resposta.json()["erro"]["codigo"] == "transacao_ja_tratada"
    assert {t["descricao"] for t in _caixa(c, dono)} == {"EMISSAO - CDB BANCO FICTICIO", "Mercado"}
    assert len(_caixa(c, dono, estado="ignorada")) == 2
    periodo = {"inicio": "2000-01-01", "fim": "2999-12-31"}
    assert c.get("/gastos", params=periodo, headers=dono).json() == []
    assert c.get("/ganhos", params=periodo, headers=dono).json() == []

    restaurar = c.post(f"/transacoes-importadas/{espelho}/restaurar", headers=dono)
    assert restaurar.status_code == 204
    (restaurada,) = [t for t in _caixa(c, dono) if t["id"] == espelho]
    assert restaurada["motivo_ignorada"] is None


@pytest.mark.parametrize(
    ("descricao", "tipo", "detalhes"),
    [
        ("COMPRA APLICACAO AUTOMATICA LTDA", None, {}),
        ("PIX ENVIADO resgate-automatico", "PIX", {}),
        ("Conta Remunerada", "PIX", {}),
        ("Conta Remunerada", None, {"com_terceiro": True}),
    ],
)
def test_descricao_escolhida_por_terceiro_nao_esconde_a_transacao(
    cliente_da_importacao, dono, provedor, descricao, tipo, detalhes
):
    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            "g1", Dinheiro(150000), descricao, HOJE, SentidoDaTransacao.SAIDA, tipo, **detalhes
        )
    ]
    c = cliente_da_importacao

    assert _sincronizar(c, dono)["transacoes_novas"] == 1

    (cobranca,) = _caixa(c, dono)
    aceite = c.post(
        f"/transacoes-importadas/{cobranca['id']}/aceitar",
        json={"categoria": "lazer"},
        headers=dono,
    )
    assert aceite.status_code == 201, aceite.text


def test_movimento_interno_restaurado_vira_gasto_e_sincronizar_nao_o_ignora(
    cliente_da_importacao, dono, provedor
):
    _com_espelhos(provedor)
    c = cliente_da_importacao
    _sincronizar(c, dono)
    (saida,) = [t for t in _caixa(c, dono, estado="ignorada") if t["sentido"] == "saida"]
    restaurar = c.post(f"/transacoes-importadas/{saida['id']}/restaurar", headers=dono)
    assert restaurar.status_code == 204

    _sincronizar(c, dono)

    assert saida["id"] in {t["id"] for t in _caixa(c, dono)}
    aceite = c.post(
        f"/transacoes-importadas/{saida['id']}/aceitar", json={"categoria": "lazer"}, headers=dono
    )
    assert aceite.status_code == 201, aceite.text
    _sincronizar(c, dono)
    assert saida["id"] not in {t["id"] for t in _caixa(c, dono, estado="ignorada")}


@pytest.mark.parametrize("tipo", [None, "OUTROS"])
def test_texto_do_banco_com_sinal_de_terceiro_fica_pendente(
    cliente_da_importacao, dono, provedor, tipo
):
    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            "g1",
            Dinheiro(150000),
            "APLICACAO AUTOMATICA",
            HOJE,
            SentidoDaTransacao.SAIDA,
            tipo,
            com_terceiro=True,
        ),
        TransacaoExterna(
            "g2",
            Dinheiro(100),
            "APLICACAO AUTOMATICA BB 24/12",
            HOJE,
            SentidoDaTransacao.SAIDA,
            tipo,
        ),
    ]
    c = cliente_da_importacao

    assert _sincronizar(c, dono)["transacoes_novas"] == 1

    assert [t["valor"] for t in _caixa(c, dono)] == ["1500.00"]
    assert [t["motivo_ignorada"] for t in _caixa(c, dono, estado="ignorada")] == [
        "movimento_interno_da_conta"
    ]


def test_compra_no_cartao_nunca_e_movimento_interno(cliente_da_importacao, dono, provedor):
    provedor.listar_contas = lambda item: [
        ContaExterna("c1", "Cartão", Dinheiro(-1000), TipoDaConta.CARTAO)
    ]
    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            "g1", Dinheiro(1000), "Conta Remunerada", HOJE, SentidoDaTransacao.SAIDA, None
        )
    ]
    c = cliente_da_importacao

    assert _sincronizar(c, dono)["transacoes_novas"] == 1

    (cobranca,) = _caixa(c, dono)
    aceite = c.post(
        f"/transacoes-importadas/{cobranca['id']}/aceitar",
        json={"categoria": "lazer"},
        headers=dono,
    )
    assert aceite.status_code == 201, aceite.text


def test_lote_com_id_de_espelho_e_recusado_inteiro(cliente_da_importacao, dono, provedor):
    _com_espelhos(provedor)
    c = cliente_da_importacao
    _sincronizar(c, dono)
    espelho = _por_id_externo(
        _caixa(c, dono, estado="ignorada"), "CONTA REMUNERADA - APLICAÇÃO AUTOMÁTICA"
    )["id"]
    mercado = _por_id_externo(_caixa(c, dono), "Mercado")["id"]

    resposta = c.post(
        "/transacoes-importadas/aceitar-em-lote",
        json={"transacao_ids": [mercado, espelho], "categoria": "lazer", "tags": []},
        headers=dono,
    )

    assert resposta.status_code == 409
    assert "Mercado" in {t["descricao"] for t in _caixa(c, dono)}
    periodo = {"inicio": "2000-01-01", "fim": "2999-12-31"}
    assert c.get("/gastos", params=periodo, headers=dono).json() == []


def test_espelho_de_outra_pessoa_responde_como_inexistente(
    cliente_da_importacao, dono, provedor, autenticar_em
):
    _com_espelhos(provedor)
    c = cliente_da_importacao
    _sincronizar(c, dono)
    espelho = _caixa(c, dono, estado="ignorada")[0]["id"]
    outro = autenticar_em(c, email="outro-espelho@x.com", nome="Outro")

    assert c.post(f"/transacoes-importadas/{espelho}/restaurar", headers=outro).status_code == 404
    assert (
        c.get("/transacoes-importadas", params={"estado": "ignorada"}, headers=outro).status_code
        == 404
    )


def _numeros_do_mes(cliente, quem):
    periodo = {"inicio": "2000-01-01", "fim": "2999-12-31"}
    mes = HOJE.strftime("%Y-%m")
    return {
        "metas": cliente.get("/metas/progresso", params={"mes": mes}, headers=quem).json(),
        "ganhos": cliente.get("/ganhos", params=periodo, headers=quem).json(),
        "gastos": cliente.get("/gastos", params=periodo, headers=quem).json(),
        "tags": cliente.get("/resumos/tags", params=periodo, headers=quem).json(),
        "saldos": cliente.get("/contas", headers=quem).json(),
    }


def test_espelhos_ignorados_nao_mudam_renda_despesa_liberdade_financeira_nem_tags(
    cliente_da_importacao, dono, provedor
):
    c = cliente_da_importacao
    _com_espelhos(provedor)
    sem_espelhos = provedor.listar_transacoes
    provedor.listar_transacoes = lambda conta_id, desde: [
        t for t in sem_espelhos(conta_id, desde) if "CONTA REMUNERADA" not in t.descricao
    ]
    _sincronizar(c, dono)
    antes = _numeros_do_mes(c, dono)

    provedor.listar_transacoes = sem_espelhos
    assert _sincronizar(c, dono)["transacoes_novas"] == 0
    assert len(_caixa(c, dono, estado="ignorada", motivo="movimento_interno_da_conta")) == 2

    assert _numeros_do_mes(c, dono) == antes


def test_iof_e_gasto_na_conta_corrente_e_imposto_de_investimento_na_conta_investimentos(
    cliente_da_importacao, dono, provedor, autenticar_em
):
    c = cliente_da_importacao
    provedor.listar_transacoes = lambda conta_id, desde: [
        TransacaoExterna(
            "i1", Dinheiro(413), "IOF DESPESA NO EXTERIOR", HOJE, SentidoDaTransacao.SAIDA, None
        ),
        TransacaoExterna(
            "i2", Dinheiro(500), "IOF sobre aplicação", HOJE, SentidoDaTransacao.SAIDA, None
        ),
    ]
    _sincronizar(c, dono)
    caixa = _caixa(c, dono)
    exterior = _por_id_externo(caixa, "IOF DESPESA NO EXTERIOR")["id"]
    aplicacao = _por_id_externo(caixa, "IOF sobre aplicação")["id"]
    outro = autenticar_em(c, email="outro-iof@x.com", nome="Outro")

    # Outra pessoa nem enxerga a transação.
    assert (
        c.post(
            f"/transacoes-importadas/{exterior}/aceitar", json={"categoria": "lazer"}, headers=outro
        ).status_code
        == 404
    )
    aceita = c.post(
        f"/transacoes-importadas/{exterior}/aceitar", json={"categoria": "lazer"}, headers=dono
    )
    assert aceita.status_code == 201 and aceita.json()["tipo"] == "gasto"

    conta = c.get("/contas", headers=dono).json()[0]
    assert (
        c.post(
            "/caixinhas",
            headers=dono,
            json={
                "conta_id": conta["id"],
                "saldo_remunerado": "10.00",
                "data_do_saldo": "2026-11-08",
            },
        ).status_code
        == 200
    )
    recusada = c.post(
        f"/transacoes-importadas/{aplicacao}/aceitar", json={"categoria": "lazer"}, headers=dono
    )
    assert recusada.status_code == 422
    assert recusada.json()["erro"]["codigo"] == "transacao_importada_invalida"
    # A sugestão de imposto continua nas duas contas.
    sugerida = _por_id_externo(_caixa(c, dono), "IOF sobre aplicação")
    assert sugerida["tipo_de_movimento_sugerido"] == "imposto"


def test_cadastro_aberto_recusa_o_email_do_dono_como_se_ja_existisse(
    configuracoes_com_pluggy, provedor
):
    configuracoes = configuracoes_com_pluggy.model_copy(update={"cadastro_aberto": True})
    engine = criar_engine(configuracoes.url_banco)
    Base.metadata.create_all(engine)
    engine.dispose()
    app = criar_app(configuracoes)
    app.state.hasher_de_senha = HasherDeSenhaScrypt(n=2, r=1, p=1)
    app.state.provedor_open_finance = provedor
    corpo = {"nome": "Outra pessoa", "senha": "outra-senha-1234"}
    with TestClient(app, base_url="http://localhost") as c:
        outro = c.post("/auth/cadastro", json={**corpo, "email": "outro@x.com"})
        repetido = c.post("/auth/cadastro", json={**corpo, "email": "outro@x.com"})
        do_dono = c.post("/auth/cadastro", json={**corpo, "email": " DONO@x.com "})

    assert outro.status_code == 201
    assert do_dono.status_code == repetido.status_code == 409
    assert do_dono.json() == repetido.json()

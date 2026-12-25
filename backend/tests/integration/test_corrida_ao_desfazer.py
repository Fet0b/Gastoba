"""Desfazer e reclassificar em pedidos simultâneos: um vale, os outros recebem o conflito."""

from datetime import date

import pytest

from gastoba.application.aceitar_transacao_importada import AceitarTransacaoImportada
from gastoba.application.consultar_impacto_da_reversao import ConsultarImpactoDaReversao
from gastoba.application.desfazer_classificacao_de_investimento import (
    DesfazerClassificacaoDeInvestimento,
)
from gastoba.application.desfazer_classificacao_importada import DesfazerClassificacaoImportada
from gastoba.application.reclassificar_transacao_importada import ReclassificarTransacaoImportada
from gastoba.domain.categoria import CategoriaDoGasto
from gastoba.domain.conta import Conta, OrigemDaConta
from gastoba.domain.dinheiro import Dinheiro
from gastoba.domain.excecoes import MovimentoDeInvestimentoNaoEncontrado, MovimentoNaoDesfazivel
from gastoba.domain.transacao_importada import (
    EstadoDaTransacaoImportada,
    SentidoDaTransacao,
    TransacaoImportada,
)
from gastoba.domain.usuario import Usuario
from gastoba.infrastructure.persistencia.repositorios import (
    RepositorioDeGastosSqlAlchemy,
    RepositorioDeMovimentosDeInvestimentoSqlAlchemy,
)
from gastoba.infrastructure.persistencia.unidade_de_trabalho import UnidadeDeTrabalhoSqlAlchemy


@pytest.fixture
def cenario(fabrica_de_sessoes):
    usuario = Usuario("Ana")
    conta = Conta(
        usuario.id, "corrente", Dinheiro(0), origem=OrigemDaConta.OPEN_FINANCE, id_externo="c1"
    )
    transacao = TransacaoImportada(
        conta.id,
        "t1",
        date(2026, 11, 1),
        "Loja Exemplo LTDA",
        Dinheiro(3330),
        SentidoDaTransacao.SAIDA,
    )
    with UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes) as uow:
        uow.usuarios.salvar(usuario)
        uow.contas.adicionar(conta)
        uow.transacoes_importadas.adicionar_se_nova(transacao)
        uow.commit()
    return usuario.id, transacao.id


def _uow(fabrica_de_sessoes):
    return UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes)


def _lancamentos(fabrica_de_sessoes, usuario_id, transacao_id):
    with _uow(fabrica_de_sessoes) as uow:
        estado = uow.transacoes_importadas.obter(usuario_id, transacao_id).estado
        return (
            estado,
            len(uow.gastos.da_transacao(usuario_id, transacao_id)),
            len(uow.movimentos_de_investimento.da_transacao(usuario_id, transacao_id)),
        )


def _um_vale_e_os_outros_recebem(resultados, erro):
    recusados = [r for r in resultados if isinstance(r, erro)]
    assert len(recusados) == len(resultados) - 1, resultados


def test_reclassificar_ao_mesmo_tempo_deixa_um_so_lancamento(
    fabrica_de_sessoes, cenario, em_paralelo
):
    usuario_id, transacao_id = cenario
    AceitarTransacaoImportada(_uow(fabrica_de_sessoes)).executar(
        usuario_id, transacao_id, CategoriaDoGasto.LAZER, []
    )
    versao = (
        ConsultarImpactoDaReversao(_uow(fabrica_de_sessoes))
        .executar(usuario_id, transacao_id)
        .versao
    )

    resultados = em_paralelo(
        RepositorioDeGastosSqlAlchemy,
        "da_transacao",
        lambda _: ReclassificarTransacaoImportada(_uow(fabrica_de_sessoes)).executar(
            usuario_id,
            transacao_id,
            "gasto",
            versao_esperada=versao,
            categoria=CategoriaDoGasto.CONFORTO,
        ),
    )

    _um_vale_e_os_outros_recebem(resultados, MovimentoNaoDesfazivel)
    assert _lancamentos(fabrica_de_sessoes, usuario_id, transacao_id) == (
        EstadoDaTransacaoImportada.ACEITA,
        1,
        0,
    )


def test_desfazer_ao_mesmo_tempo_reabre_uma_vez(fabrica_de_sessoes, cenario, em_paralelo):
    usuario_id, transacao_id = cenario
    AceitarTransacaoImportada(_uow(fabrica_de_sessoes)).executar(
        usuario_id, transacao_id, CategoriaDoGasto.LAZER, []
    )

    resultados = em_paralelo(
        RepositorioDeGastosSqlAlchemy,
        "da_transacao",
        lambda _: DesfazerClassificacaoImportada(_uow(fabrica_de_sessoes)).executar(
            usuario_id, transacao_id
        ),
    )

    _um_vale_e_os_outros_recebem(resultados, MovimentoNaoDesfazivel)
    assert _lancamentos(fabrica_de_sessoes, usuario_id, transacao_id) == (
        EstadoDaTransacaoImportada.PENDENTE,
        0,
        0,
    )


def test_desfazer_o_aporte_ao_mesmo_tempo_reabre_uma_vez(fabrica_de_sessoes, cenario, em_paralelo):
    usuario_id, transacao_id = cenario
    aporte = AceitarTransacaoImportada(_uow(fabrica_de_sessoes)).executar(
        usuario_id, transacao_id, None, [], como_investimento=True
    )

    resultados = em_paralelo(
        RepositorioDeMovimentosDeInvestimentoSqlAlchemy,
        "obter",
        lambda _: DesfazerClassificacaoDeInvestimento(_uow(fabrica_de_sessoes)).executar(
            usuario_id, aporte.id, caixa_de_entrada_disponivel=True
        ),
    )

    # Quem chega depois já não encontra o movimento.
    _um_vale_e_os_outros_recebem(resultados, MovimentoDeInvestimentoNaoEncontrado)
    assert _lancamentos(fabrica_de_sessoes, usuario_id, transacao_id) == (
        EstadoDaTransacaoImportada.PENDENTE,
        0,
        0,
    )

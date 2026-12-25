"""Duas requisições simultâneas sobre a mesma transação importada: só uma pode valer."""

from datetime import date
from uuid import uuid4

import pytest

from gastoba.application.aceitar_transacao_importada import AceitarTransacaoImportada
from gastoba.application.aceitar_transacao_importada_dividida import (
    AceitarTransacaoImportadaDividida,
)
from gastoba.application.aceitar_transacoes_importadas_em_lote import (
    AceitarTransacoesImportadasEmLote,
)
from gastoba.application.classificar_transferencia import ClassificarTransferencia
from gastoba.application.ignorar_transacao_importada import IgnorarTransacaoImportada
from gastoba.domain.categoria import CategoriaDoGasto
from gastoba.domain.conta import Conta, OrigemDaConta, PapelDaConta
from gastoba.domain.dinheiro import Dinheiro
from gastoba.domain.divisao_da_transacao import ParteDaTransacao
from gastoba.domain.excecoes import TransacaoJaTratada
from gastoba.domain.transacao_importada import (
    EstadoDaTransacaoImportada,
    SentidoDaTransacao,
    TransacaoImportada,
)
from gastoba.domain.usuario import Usuario
from gastoba.infrastructure.persistencia.repositorios import (
    RepositorioDeTransacoesImportadasSqlAlchemy,
)
from gastoba.infrastructure.persistencia.transferencias import (
    RepositorioDeTransferenciasSqlAlchemy,
)
from gastoba.infrastructure.persistencia.unidade_de_trabalho import UnidadeDeTrabalhoSqlAlchemy

LAZER = CategoriaDoGasto.LAZER


def _aceitar(uow, usuario, transacao, _outra):
    AceitarTransacaoImportada(uow).executar(usuario, transacao, LAZER, [])


def _aceitar_em_lote(uow, usuario, transacao, _outra):
    AceitarTransacoesImportadasEmLote(uow).executar(usuario, [transacao], LAZER, [])


def _dividir(uow, usuario, transacao, _outra):
    partes = [ParteDaTransacao(LAZER, (), 50), ParteDaTransacao(LAZER, (), 50)]
    AceitarTransacaoImportadaDividida(uow).executar(usuario, transacao, partes)


def _ignorar(uow, usuario, transacao, _outra):
    IgnorarTransacaoImportada(uow).executar(usuario, transacao)


def _transferir(uow, usuario, transacao, outra):
    ClassificarTransferencia(uow).executar(usuario, transacao, outra)


@pytest.fixture
def cenario(fabrica_de_sessoes):
    usuario = Usuario("Ana")
    contas = [
        Conta(usuario.id, nome, Dinheiro(0), origem=OrigemDaConta.OPEN_FINANCE, id_externo=nome)
        for nome in ("corrente", "investimentos")
    ]
    transacao = TransacaoImportada(
        contas[0].id,
        str(uuid4()),
        date(2026, 11, 1),
        "Mercado",
        Dinheiro(1000),
        SentidoDaTransacao.SAIDA,
    )
    with UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes) as uow:
        uow.usuarios.salvar(usuario)
        for conta, papel in zip(
            contas, (PapelDaConta.CORRENTE, PapelDaConta.INVESTIMENTO), strict=True
        ):
            uow.contas.adicionar(conta)
            uow.contas.definir_papel(usuario.id, conta.id, papel)
        uow.transacoes_importadas.adicionar_se_nova(transacao)
        uow.commit()
    return usuario.id, transacao.id, contas[1].id


@pytest.mark.parametrize(
    ("atrasada", "leitura_vencida"),
    # O lote confere o sentido de todas e lê de novo ao aceitar: a corrida é na segunda leitura.
    [(_aceitar, 1), (_aceitar_em_lote, 2), (_dividir, 1), (_ignorar, 1), (_transferir, 1)],
)
def test_quem_leu_a_pendente_antes_de_outra_a_aceitar_nao_grava_nada(
    fabrica_de_sessoes, cenario, monkeypatch, atrasada, leitura_vencida
):
    usuario_id, transacao_id, outra_conta_id = cenario
    original = RepositorioDeTransacoesImportadasSqlAlchemy.obter
    leituras = []

    def obter_e_perder_a_corrida(self, *argumentos):
        lida = original(self, *argumentos)
        leituras.append(lida)
        if len(leituras) == leitura_vencida:
            _aceitar(
                UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes), usuario_id, transacao_id, None
            )
        return lida

    monkeypatch.setattr(
        RepositorioDeTransacoesImportadasSqlAlchemy, "obter", obter_e_perder_a_corrida
    )

    with pytest.raises(TransacaoJaTratada):
        atrasada(
            UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes),
            usuario_id,
            transacao_id,
            outra_conta_id,
        )

    with UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes) as uow:
        assert len(uow.gastos.da_transacao(usuario_id, transacao_id)) == 1
        assert uow.transferencias.da_transacao(usuario_id, transacao_id) is None
        lida = uow.transacoes_importadas.obter(usuario_id, transacao_id)
        assert lida.estado == EstadoDaTransacaoImportada.ACEITA


def test_duas_transferencias_da_mesma_transacao_gravam_so_uma(
    fabrica_de_sessoes, cenario, monkeypatch
):
    usuario_id, transacao_id, outra_conta_id = cenario
    original = RepositorioDeTransferenciasSqlAlchemy.da_transacao
    leituras = []

    def conferir_e_perder_a_corrida(self, *argumentos):
        lida = original(self, *argumentos)
        leituras.append(lida)
        if len(leituras) == 1:
            _transferir(
                UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes),
                usuario_id,
                transacao_id,
                outra_conta_id,
            )
        return lida

    monkeypatch.setattr(
        RepositorioDeTransferenciasSqlAlchemy, "da_transacao", conferir_e_perder_a_corrida
    )

    with pytest.raises(TransacaoJaTratada):
        _transferir(
            UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes),
            usuario_id,
            transacao_id,
            outra_conta_id,
        )

    with UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes) as uow:
        assert uow.transferencias.da_transacao(usuario_id, transacao_id) is not None

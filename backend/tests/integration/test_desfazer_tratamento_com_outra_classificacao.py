"""Desfazer o tratamento de um aporte não pode contar a mesma transação duas vezes."""

from datetime import UTC, date, datetime

import pytest

from gastoba.application.aceitar_transacao_importada import AceitarTransacaoImportada
from gastoba.application.aceitar_transacao_importada_dividida import (
    AceitarTransacaoImportadaDividida,
)
from gastoba.application.aprovar_tratamentos_de_aporte import AprovarTratamentosDeAporte
from gastoba.application.classificar_transferencia import ClassificarTransferencia
from gastoba.application.consultar_impacto_da_reversao import ConsultarImpactoDaReversao
from gastoba.application.desfazer_classificacao_de_investimento import (
    DesfazerClassificacaoDeInvestimento,
)
from gastoba.application.desfazer_classificacao_importada import DesfazerClassificacaoImportada
from gastoba.application.desfazer_tratamento_de_aporte import DesfazerTratamentoDeAporte
from gastoba.application.excluir_aporte_sem_investimento import ExcluirAporteSemInvestimento
from gastoba.application.ignorar_transacao_importada import IgnorarTransacaoImportada
from gastoba.application.mesclar_aporte_sem_investimento import MesclarAporteSemInvestimento
from gastoba.application.reclassificar_transacao_importada import ReclassificarTransacaoImportada
from gastoba.domain.categoria import CategoriaDoGasto
from gastoba.domain.conta import Conta, OrigemDaConta, PapelDaConta
from gastoba.domain.dinheiro import Dinheiro
from gastoba.domain.divisao_da_transacao import ParteDaTransacao
from gastoba.domain.excecoes import MovimentoNaoDesfazivel
from gastoba.domain.movimento_de_investimento import MovimentoDeInvestimento, TipoDeMovimento
from gastoba.domain.transacao_importada import (
    EstadoDaTransacaoImportada,
    SentidoDaTransacao,
    TransacaoImportada,
)
from gastoba.domain.usuario import Usuario
from gastoba.infrastructure.persistencia.unidade_de_trabalho import UnidadeDeTrabalhoSqlAlchemy

DIA = date(2026, 11, 1)


class Relogio:
    def agora(self) -> datetime:
        return datetime(2026, 11, 2, 12, tzinfo=UTC)


class Cenario:
    def __init__(self, fabrica_de_sessoes) -> None:
        self._fabrica = fabrica_de_sessoes
        self.usuario = Usuario("Ana")
        self.contas = [
            Conta(
                self.usuario.id,
                nome,
                Dinheiro(0),
                origem=OrigemDaConta.OPEN_FINANCE,
                id_externo=nome,
            )
            for nome in ("corrente", "investimentos")
        ]
        self.transacao = TransacaoImportada(
            self.contas[0].id,
            "t1",
            DIA,
            "Aplicação em CDB",
            Dinheiro(30000),
            SentidoDaTransacao.SAIDA,
        )
        with self.uow() as uow:
            uow.usuarios.salvar(self.usuario)
            for conta, papel in zip(
                self.contas, (PapelDaConta.CORRENTE, PapelDaConta.INVESTIMENTO), strict=True
            ):
                uow.contas.adicionar(conta)
                uow.contas.definir_papel(self.usuario.id, conta.id, papel)
            uow.transacoes_importadas.adicionar_se_nova(self.transacao)
            uow.commit()

    def uow(self) -> UnidadeDeTrabalhoSqlAlchemy:
        return UnidadeDeTrabalhoSqlAlchemy(self._fabrica)

    def aceitar_como_aporte(self) -> MovimentoDeInvestimento:
        return AceitarTransacaoImportada(self.uow()).executar(
            self.usuario.id, self.transacao.id, None, [], como_investimento=True
        )

    def excluir(self, aporte: MovimentoDeInvestimento, *, aprovar: bool = True):
        tratamento = ExcluirAporteSemInvestimento(self.uow(), Relogio()).executar(
            self.usuario.id, aporte.id
        )
        if aprovar:
            AprovarTratamentosDeAporte(self.uow(), Relogio()).executar(self.usuario.id)
        return tratamento

    def desfazer(self, tratamento) -> None:
        DesfazerTratamentoDeAporte(self.uow(), Relogio()).executar(self.usuario.id, tratamento.id)

    def aportes(self) -> list[int]:
        with self.uow() as uow:
            return sorted(
                m.valor.centavos
                for m in uow.movimentos_de_investimento.listar(self.usuario.id, date.min, date.max)
                if m.tipo == TipoDeMovimento.APORTE
            )

    def estado(self) -> EstadoDaTransacaoImportada:
        with self.uow() as uow:
            return uow.transacoes_importadas.obter(self.usuario.id, self.transacao.id).estado


@pytest.fixture
def cenario(fabrica_de_sessoes):
    return Cenario(fabrica_de_sessoes)


def _aceitar_como_gasto(cenario):
    AceitarTransacaoImportada(cenario.uow()).executar(
        cenario.usuario.id, cenario.transacao.id, CategoriaDoGasto.LAZER, []
    )


def _aceitar_de_novo_como_aporte(cenario):
    cenario.aceitar_como_aporte()


def _dividir(cenario):
    partes = [ParteDaTransacao(CategoriaDoGasto.LAZER, (), 50)] * 2
    AceitarTransacaoImportadaDividida(cenario.uow()).executar(
        cenario.usuario.id, cenario.transacao.id, partes
    )


def _transferir(cenario):
    ClassificarTransferencia(cenario.uow()).executar(
        cenario.usuario.id, cenario.transacao.id, cenario.contas[1].id
    )


def _ignorar(cenario):
    IgnorarTransacaoImportada(cenario.uow()).executar(cenario.usuario.id, cenario.transacao.id)


@pytest.mark.parametrize(
    "classificar",
    [_aceitar_como_gasto, _aceitar_de_novo_como_aporte, _dividir, _transferir, _ignorar],
)
def test_com_outra_classificacao_o_desfazer_e_recusado(cenario, classificar):
    tratamento = cenario.excluir(cenario.aceitar_como_aporte())
    classificar(cenario)
    antes = cenario.aportes(), cenario.estado()

    with pytest.raises(MovimentoNaoDesfazivel):
        cenario.desfazer(tratamento)

    assert (cenario.aportes(), cenario.estado()) == antes
    with cenario.uow() as uow:
        assert uow.tratamentos.obter(cenario.usuario.id, tratamento.id).ativo


@pytest.mark.parametrize("aprovar", [False, True])
def test_sem_outra_classificacao_o_aporte_volta_identico(cenario, aprovar):
    aporte = cenario.aceitar_como_aporte()
    tratamento = cenario.excluir(aporte, aprovar=aprovar)

    cenario.desfazer(tratamento)

    assert cenario.aportes() == [30000]
    assert cenario.estado() == EstadoDaTransacaoImportada.ACEITA


def test_desfazer_a_mescla_de_um_aporte_repetido_de_outra_origem(cenario):
    repetido = cenario.aceitar_como_aporte()
    manual = MovimentoDeInvestimento(
        cenario.contas[0].id, TipoDeMovimento.APORTE, Dinheiro(30000), "Aplicação em CDB", DIA
    )
    with cenario.uow() as uow:
        uow.movimentos_de_investimento.adicionar(manual)
        uow.commit()
    tratamento = MesclarAporteSemInvestimento(cenario.uow(), Relogio()).executar(
        cenario.usuario.id, repetido.id, manual.id
    )
    AprovarTratamentosDeAporte(cenario.uow(), Relogio()).executar(cenario.usuario.id)

    cenario.desfazer(tratamento)

    assert cenario.aportes() == [30000, 30000]
    assert cenario.estado() == EstadoDaTransacaoImportada.ACEITA


def test_parte_irma_de_uma_divisao_nao_impede_o_desfazer(cenario):
    partes = [ParteDaTransacao(None, (), 50, como_investimento=True)] * 2
    primeira, _ = AceitarTransacaoImportadaDividida(cenario.uow()).executar(
        cenario.usuario.id, cenario.transacao.id, partes
    )
    tratamento = cenario.excluir(primeira, aprovar=False)

    cenario.desfazer(tratamento)

    assert cenario.aportes() == [15000, 15000]


def _versao(cenario) -> str:
    consulta = ConsultarImpactoDaReversao(cenario.uow())
    return consulta.executar(cenario.usuario.id, cenario.transacao.id).versao


def _desfazer_pela_transacao(cenario, _aporte):
    DesfazerClassificacaoImportada(cenario.uow()).executar(
        cenario.usuario.id, cenario.transacao.id, versao_esperada=_versao(cenario)
    )


def _reclassificar(cenario, _aporte):
    ReclassificarTransacaoImportada(cenario.uow()).executar(
        cenario.usuario.id,
        cenario.transacao.id,
        "gasto",
        categoria=CategoriaDoGasto.LAZER,
        versao_esperada=_versao(cenario),
    )


def _desfazer_pelo_movimento(cenario, aporte):
    DesfazerClassificacaoDeInvestimento(cenario.uow()).executar(
        cenario.usuario.id, aporte.id, caixa_de_entrada_disponivel=True
    )


def _excluir_sem_aprovar(cenario, aporte):
    return cenario.excluir(aporte, aprovar=False)


def _manter_o_aporte_numa_mescla(cenario, aporte):
    """O aporte da transação é o que fica: outro, repetido, é mesclado nele."""
    repetido = MovimentoDeInvestimento(
        cenario.contas[0].id, TipoDeMovimento.APORTE, Dinheiro(30000), "Aplicação em CDB", DIA
    )
    with cenario.uow() as uow:
        uow.movimentos_de_investimento.adicionar(repetido)
        uow.commit()
    return MesclarAporteSemInvestimento(cenario.uow(), Relogio()).executar(
        cenario.usuario.id, repetido.id, aporte.id
    )


@pytest.mark.parametrize("tratar", [_excluir_sem_aprovar, _manter_o_aporte_numa_mescla])
@pytest.mark.parametrize(
    "desfazer", [_desfazer_pela_transacao, _reclassificar, _desfazer_pelo_movimento]
)
def test_com_tratamento_ativo_a_classificacao_so_sai_depois_dele(cenario, tratar, desfazer):
    aporte = cenario.aceitar_como_aporte()
    tratamento = tratar(cenario, aporte)
    antes = cenario.aportes(), cenario.estado()

    with pytest.raises(MovimentoNaoDesfazivel, match="Desfaça o tratamento"):
        desfazer(cenario, aporte)

    assert (cenario.aportes(), cenario.estado()) == antes
    cenario.desfazer(tratamento)
    desfazer(cenario, aporte)
    assert cenario.estado() != EstadoDaTransacaoImportada.IGNORADA
    with cenario.uow() as uow:
        assert not uow.movimentos_de_investimento.obter(cenario.usuario.id, aporte.id)

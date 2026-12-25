"""Ações da mesma pessoa ao mesmo tempo: nenhum valor conta duas vezes nem some."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from gastoba.application.aceitar_transacao_importada import AceitarTransacaoImportada
from gastoba.application.aprovar_tratamentos_de_aporte import AprovarTratamentosDeAporte
from gastoba.application.classificar_transferencia import ClassificarTransferencia
from gastoba.application.completar_par_da_transferencia import CompletarParDaTransferencia
from gastoba.application.definir_guardado_nas_metas import DefinirGuardadoNasMetas
from gastoba.application.desfazer_tratamento_de_aporte import DesfazerTratamentoDeAporte
from gastoba.application.excluir_aporte_sem_investimento import ExcluirAporteSemInvestimento
from gastoba.application.excluir_conta import ExcluirConta
from gastoba.application.excluir_destinacao_cadastrada import ExcluirDestinacaoCadastrada
from gastoba.application.lancar_operacao_manual import LancarOperacaoManual
from gastoba.application.mesclar_aporte_sem_investimento import MesclarAporteSemInvestimento
from gastoba.application.registrar_ganho import RegistrarGanho
from gastoba.application.registrar_gasto import RegistrarGasto
from gastoba.application.sincronizar_contas_bancarias import SincronizarContasBancarias
from gastoba.domain.caixinha_marcada import CaixinhaMarcada
from gastoba.domain.categoria import CategoriaDoGasto
from gastoba.domain.conta import Conta, OrigemDaConta, PapelDaConta
from gastoba.domain.destinacao_cadastrada import DestinacaoCadastrada
from gastoba.domain.dinheiro import Dinheiro
from gastoba.domain.email import Email
from gastoba.domain.excecoes import ContaNaoEncontrada, ErroDeDominio
from gastoba.domain.movimento_de_investimento import MovimentoDeInvestimento, TipoDeMovimento
from gastoba.domain.operacao import TipoDeOperacao
from gastoba.domain.portas import (
    ContaExterna,
    InvestimentoExterno,
    OperacaoExterna,
    TransacaoExterna,
)
from gastoba.domain.tag import Tag
from gastoba.domain.transacao_importada import (
    EstadoDaTransacaoImportada,
    SentidoDaTransacao,
    TransacaoImportada,
)
from gastoba.domain.usuario import Usuario
from gastoba.infrastructure.persistencia.operacoes import RepositorioDeOperacoesSqlAlchemy
from gastoba.infrastructure.persistencia.repositorios import (
    RepositorioDeContasSqlAlchemy,
    RepositorioDeGuardadoNasMetasSqlAlchemy,
    RepositorioDeTransacoesImportadasSqlAlchemy,
)
from gastoba.infrastructure.persistencia.transferencias import (
    RepositorioDeTransferenciasSqlAlchemy,
)
from gastoba.infrastructure.persistencia.tratamentos import RepositorioDeTratamentosSqlAlchemy
from gastoba.infrastructure.persistencia.unidade_de_trabalho import UnidadeDeTrabalhoSqlAlchemy

DIA = date(2026, 11, 1)


class Relogio:
    def agora(self) -> datetime:
        return datetime(2026, 11, 2, 12, tzinfo=UTC)


class Cenario:
    """Ana (dona da importação), com a conta corrente e a de investimentos conectadas."""

    def __init__(self, fabrica_de_sessoes) -> None:
        self._fabrica = fabrica_de_sessoes
        self.usuario = Usuario("Ana", email=Email("ana@x.com"))
        self.corrente, self.investimentos = [
            Conta(
                self.usuario.id,
                nome,
                Dinheiro(0),
                origem=OrigemDaConta.OPEN_FINANCE,
                id_externo=nome,
            )
            for nome in ("corrente", "investimentos")
        ]
        with self.uow() as uow:
            uow.usuarios.salvar(self.usuario)
            for conta, papel in (
                (self.corrente, PapelDaConta.CORRENTE),
                (self.investimentos, PapelDaConta.INVESTIMENTO),
            ):
                uow.contas.adicionar(conta)
                uow.contas.definir_papel(self.usuario.id, conta.id, papel)
            uow.commit()

    def uow(self) -> UnidadeDeTrabalhoSqlAlchemy:
        return UnidadeDeTrabalhoSqlAlchemy(self._fabrica)

    def transacao(self, conta, sentido, descricao="Pix Ana", id_externo=None) -> TransacaoImportada:
        transacao = TransacaoImportada(
            conta.id,
            id_externo or f"{conta.id_externo}-{sentido}-{descricao}",
            DIA,
            descricao,
            Dinheiro(30000),
            sentido,
        )
        with self.uow() as uow:
            uow.transacoes_importadas.adicionar_se_nova(transacao)
            uow.commit()
        return transacao

    def estado(self, transacao) -> EstadoDaTransacaoImportada:
        with self.uow() as uow:
            return uow.transacoes_importadas.obter(self.usuario.id, transacao.id).estado

    def aporte(self) -> MovimentoDeInvestimento:
        movimento = MovimentoDeInvestimento(
            self.corrente.id, TipoDeMovimento.APORTE, Dinheiro(30000), "Aplicação em CDB", DIA
        )
        with self.uow() as uow:
            uow.movimentos_de_investimento.adicionar(movimento)
            uow.commit()
        return movimento

    def aportes_tratados(self) -> list:
        with self.uow() as uow:
            return [t.movimento_id for t in uow.tratamentos.listar(self.usuario.id) if t.ativo]


@pytest.fixture
def cenario(fabrica_de_sessoes):
    return Cenario(fabrica_de_sessoes)


def _recusas(resultados) -> int:
    return sum(isinstance(r, ErroDeDominio) for r in resultados)


def test_mesclar_dois_aportes_um_no_outro_mantem_um_deles_nos_totais(cenario, em_paralelo):
    pares = [cenario.aporte(), cenario.aporte()]

    resultados = em_paralelo(
        RepositorioDeTratamentosSqlAlchemy,
        "ativo_do_movimento",
        lambda i: MesclarAporteSemInvestimento(cenario.uow(), Relogio()).executar(
            cenario.usuario.id, pares[i].id, pares[1 - i].id
        ),
        vezes=2,
    )

    assert _recusas(resultados) == 1, resultados
    assert len(cenario.aportes_tratados()) == 1


def test_excluir_o_mesmo_aporte_ao_mesmo_tempo_grava_um_tratamento(cenario, em_paralelo):
    aporte = cenario.aporte()

    resultados = em_paralelo(
        RepositorioDeTratamentosSqlAlchemy,
        "ativo_do_movimento",
        lambda _: ExcluirAporteSemInvestimento(cenario.uow(), Relogio()).executar(
            cenario.usuario.id, aporte.id
        ),
    )

    assert _recusas(resultados) == 3, resultados
    assert cenario.aportes_tratados() == [aporte.id]


def test_completar_o_par_com_duas_transacoes_usa_uma_e_deixa_a_outra_na_caixa(cenario, em_paralelo):
    saida = cenario.transacao(cenario.corrente, SentidoDaTransacao.SAIDA)
    entradas = [
        cenario.transacao(cenario.investimentos, SentidoDaTransacao.ENTRADA, f"Pix {i}")
        for i in range(2)
    ]
    transferencia = ClassificarTransferencia(cenario.uow()).executar(
        cenario.usuario.id, saida.id, cenario.investimentos.id
    )

    resultados = em_paralelo(
        RepositorioDeTransferenciasSqlAlchemy,
        "obter",
        lambda i: CompletarParDaTransferencia(cenario.uow()).executar(
            cenario.usuario.id, transferencia.id, entradas[i].id
        ),
        vezes=2,
    )

    assert _recusas(resultados) == 1, resultados
    assert sorted(cenario.estado(t) for t in entradas) == [
        EstadoDaTransacaoImportada.ACEITA,
        EstadoDaTransacaoImportada.PENDENTE,
    ]


@pytest.mark.parametrize(
    "primeiro_a_ler", ["aceitar", "desfazer"], ids=["aceitar-le-antes", "desfazer-junto"]
)
def test_aceitar_enquanto_o_tratamento_e_desfeito_conta_a_transacao_uma_vez(
    cenario, em_paralelo, monkeypatch, primeiro_a_ler
):
    transacao = cenario.transacao(cenario.corrente, SentidoDaTransacao.SAIDA, "Aplicação em CDB")
    usuario = cenario.usuario.id
    aporte = AceitarTransacaoImportada(cenario.uow()).executar(
        usuario, transacao.id, None, [], como_investimento=True
    )
    tratamento = ExcluirAporteSemInvestimento(cenario.uow(), Relogio()).executar(usuario, aporte.id)
    AprovarTratamentosDeAporte(cenario.uow(), Relogio()).executar(usuario)

    def aceitar():
        AceitarTransacaoImportada(cenario.uow()).executar(
            usuario, transacao.id, CategoriaDoGasto.LAZER, []
        )

    def desfazer():
        DesfazerTratamentoDeAporte(cenario.uow(), Relogio()).executar(usuario, tratamento.id)

    if primeiro_a_ler == "desfazer":
        em_paralelo(
            RepositorioDeTransacoesImportadasSqlAlchemy,
            "obter",
            lambda i: (aceitar, desfazer)[i](),
            vezes=2,
        )
    else:
        original = RepositorioDeTransacoesImportadasSqlAlchemy.obter
        leituras = []

        def obter_e_perder_a_corrida(self, *argumentos):
            lida = original(self, *argumentos)
            leituras.append(lida)
            if len(leituras) == 1:
                desfazer()
            return lida

        monkeypatch.setattr(
            RepositorioDeTransacoesImportadasSqlAlchemy, "obter", obter_e_perder_a_corrida
        )
        with pytest.raises(ErroDeDominio):
            aceitar()

    with cenario.uow() as uow:
        gastos = uow.gastos.da_transacao(usuario, transacao.id)
        ativo = uow.tratamentos.obter(usuario, tratamento.id).ativo
    # Ou o aporte voltou (sem gasto), ou a transação virou gasto (e o aporte segue excluído).
    assert (len(gastos), ativo) in [(0, False), (1, True)]


def test_aprovar_enquanto_o_tratamento_e_desfeito_nao_reabre_um_aporte_restaurado(
    cenario, em_paralelo
):
    transacao = cenario.transacao(cenario.corrente, SentidoDaTransacao.SAIDA, "Aplicação em CDB")
    usuario = cenario.usuario.id
    aporte = AceitarTransacaoImportada(cenario.uow()).executar(
        usuario, transacao.id, None, [], como_investimento=True
    )
    tratamento = ExcluirAporteSemInvestimento(cenario.uow(), Relogio()).executar(usuario, aporte.id)

    def agir(indice):
        if indice == 0:
            return AprovarTratamentosDeAporte(cenario.uow(), Relogio()).executar(usuario)
        return DesfazerTratamentoDeAporte(cenario.uow(), Relogio()).executar(usuario, tratamento.id)

    em_paralelo(RepositorioDeTratamentosSqlAlchemy, "listar", agir, vezes=2)

    with cenario.uow() as uow:
        assert not uow.tratamentos.obter(usuario, tratamento.id).ativo
    assert cenario.estado(transacao) == EstadoDaTransacaoImportada.ACEITA


class BancoComUmLancamentoNovo:
    """Provedor com o mínimo: uma conta com transações ou um investimento com operações."""

    def __init__(self, contas=(), transacoes=(), investimentos=(), operacoes=()) -> None:
        self.contas, self.transacoes = list(contas), list(transacoes)
        self.investimentos, self.operacoes = list(investimentos), list(operacoes)

    def listar_contas(self, id_do_item):
        return self.contas

    def listar_transacoes(self, id_da_conta, desde):
        return self.transacoes if id_da_conta == "corrente" else []

    def listar_investimentos(self, id_do_item):
        return self.investimentos

    def listar_operacoes_do_investimento(self, id_do_investimento):
        return self.operacoes


def _sincronizar(cenario, banco):
    return SincronizarContasBancarias(
        cenario.uow(), banco, Relogio(), ("item-1",), "ana@x.com", 30
    ).executar()


def test_aceitar_enquanto_a_sincronizacao_forma_a_transferencia_nao_conta_em_dobro(
    cenario, em_paralelo
):
    entrada = cenario.transacao(cenario.investimentos, SentidoDaTransacao.ENTRADA)
    banco = BancoComUmLancamentoNovo(
        contas=[ContaExterna("corrente", "corrente", Dinheiro(0))],
        transacoes=[
            TransacaoExterna("nova", Dinheiro(30000), "Pix Ana", DIA, SentidoDaTransacao.SAIDA)
        ],
    )

    def agir(indice):
        if indice == 0:
            return _sincronizar(cenario, banco)
        return AceitarTransacaoImportada(cenario.uow()).executar(
            cenario.usuario.id, entrada.id, None, []
        )

    resultados = em_paralelo(RepositorioDeTransacoesImportadasSqlAlchemy, "obter", agir, vezes=2)

    with cenario.uow() as uow:
        ganhos = uow.ganhos.da_transacao(cenario.usuario.id, entrada.id)
        transferencia = uow.transferencias.da_transacao(cenario.usuario.id, entrada.id)
    assert (len(ganhos), transferencia is not None) in [(1, False), (0, True)], resultados


def test_lancar_a_mao_enquanto_a_sincronizacao_traz_a_mesma_operacao_grava_uma(
    cenario, em_paralelo
):
    cdb = InvestimentoExterno("i1", "CDB Exemplo", "FIXED_INCOME", "CDB", Dinheiro(189000), "{}")
    with cenario.uow() as uow:
        uow.investimentos.salvar_posicao(cenario.usuario.id, cdb, DIA)
        (posicao,) = uow.investimentos.listar_posicoes(cenario.usuario.id)
        uow.commit()
    banco = BancoComUmLancamentoNovo(
        investimentos=[cdb],
        operacoes=[OperacaoExterna("o1", "BUY", DIA, None, Dinheiro(10000))],
    )

    def agir(indice):
        if indice == 0:
            return _sincronizar(cenario, banco)
        return LancarOperacaoManual(cenario.uow()).executar(
            cenario.usuario.id,
            posicao.id,
            TipoDeOperacao.COMPRA,
            DIA,
            Decimal(1),
            Dinheiro(10000),
        )

    em_paralelo(RepositorioDeOperacoesSqlAlchemy, "listar_da_posicao", agir, vezes=2)

    with cenario.uow() as uow:
        compras = [
            o
            for o in uow.operacoes.listar_da_posicao(cenario.usuario.id, posicao.id)
            if o.tipo == TipoDeOperacao.COMPRA
        ]
    assert [c.valor_bruto for c in compras] == [Dinheiro(10000)]


def test_marcar_uma_caixinha_que_esta_sendo_excluida_nao_quebra(cenario, em_paralelo):
    usuario = cenario.usuario.id
    viagem = DestinacaoCadastrada.criar(usuario, "viagem")
    with cenario.uow() as uow:
        uow.destinacoes_cadastradas.adicionar(viagem)
        uow.commit()

    def agir(indice):
        if indice == 0:
            return DefinirGuardadoNasMetas(cenario.uow()).executar(
                usuario, True, [CaixinhaMarcada(CategoriaDoGasto.LAZER, Tag("viagem"))]
            )
        return ExcluirDestinacaoCadastrada(cenario.uow()).executar(usuario, viagem.id)

    # Qualquer erro que não seja de domínio sai daqui como exceção.
    em_paralelo(RepositorioDeGuardadoNasMetasSqlAlchemy, "tags_cadastradas", agir, vezes=2)


def _lancar_gasto(uow, usuario_id, conta_id):
    return RegistrarGasto(uow).executar(
        usuario_id, conta_id, Dinheiro(100), "Padaria", DIA, CategoriaDoGasto.LAZER, []
    )


def _lancar_ganho(uow, usuario_id, conta_id):
    return RegistrarGanho(uow).executar(usuario_id, conta_id, Dinheiro(100), "Venda", DIA, [])


@pytest.mark.parametrize("lancar", [_lancar_gasto, _lancar_ganho])
def test_lancar_enquanto_a_conta_e_excluida_vale_ou_nao_acha_a_conta(
    fabrica_de_sessoes, em_paralelo, lancar
):
    def uow():
        return UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes)

    usuario = Usuario("Ana")
    conta = Conta(usuario.id, "Carteira", Dinheiro(0))
    with uow() as u:
        u.usuarios.salvar(usuario)
        u.contas.adicionar(conta)
        u.commit()

    def agir(indice):
        if indice:
            return ExcluirConta(uow()).executar(usuario.id, conta.id)
        return lancar(uow(), usuario.id, conta.id)

    lancado, excluida = em_paralelo(RepositorioDeContasSqlAlchemy, "obter", agir, vezes=2)

    assert excluida is None
    assert isinstance(lancado, ContaNaoEncontrada) or not isinstance(lancado, ErroDeDominio)
    with uow() as u:
        assert u.contas.obter(usuario.id, conta.id) is None

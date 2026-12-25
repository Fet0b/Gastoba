"""Escritas de investimento simultâneas são avaliadas uma de cada vez, por pessoa."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from gastoba.application.aceitar_transacao_importada import AceitarTransacaoImportada
from gastoba.application.alocar_caixinha import AlocarCaixinha
from gastoba.application.associar_compra_a_destinacao import AssociarCompraADestinacao
from gastoba.application.associar_movimento_ao_investimento import (
    AssociarMovimentoAoInvestimento,
)
from gastoba.application.definir_destinacoes_do_investimento import (
    DefinirDestinacoesDoInvestimento,
)
from gastoba.application.excluir_operacao import ExcluirOperacao
from gastoba.application.lancar_operacao_manual import LancarOperacaoManual
from gastoba.application.mesclar_aporte_sem_investimento import MesclarAporteSemInvestimento
from gastoba.application.realocar_destinacao import RealocarDestinacao
from gastoba.domain.alocacao_de_caixinha import AlocacaoDeCaixinha
from gastoba.domain.categoria import CategoriaDoGasto
from gastoba.domain.conta import Conta, OrigemDaConta
from gastoba.domain.destinacao import Destinacao, ParteDeDestinacao
from gastoba.domain.destinacao_cadastrada import DestinacaoCadastrada
from gastoba.domain.dinheiro import Dinheiro
from gastoba.domain.excecoes import (
    AporteJaTratado,
    CoberturaInvalida,
    ErroDeDominio,
    MovimentoJaAssociado,
    PrincipalInsuficiente,
    SemValorADestinar,
)
from gastoba.domain.gasto import Gasto
from gastoba.domain.movimento_de_investimento import MovimentoDeInvestimento, TipoDeMovimento
from gastoba.domain.operacao import Operacao, OrigemDaOperacao, TipoDeOperacao
from gastoba.domain.portas import InvestimentoExterno
from gastoba.domain.tag import Tag
from gastoba.domain.transacao_importada import SentidoDaTransacao, TransacaoImportada
from gastoba.domain.usuario import Usuario
from gastoba.infrastructure.persistencia.operacoes import (
    RepositorioDeAlocacoesSqlAlchemy,
    RepositorioDeOperacoesSqlAlchemy,
)
from gastoba.infrastructure.persistencia.repositorios import (
    RepositorioDeCoberturasSqlAlchemy,
    RepositorioDeDestinacoesSqlAlchemy,
    RepositorioDeMovimentosDeInvestimentoSqlAlchemy,
)
from gastoba.infrastructure.persistencia.tratamentos import RepositorioDeTratamentosSqlAlchemy
from gastoba.infrastructure.persistencia.unidade_de_trabalho import UnidadeDeTrabalhoSqlAlchemy

HOJE = date(2026, 11, 20)


class Relogio:
    def agora(self) -> datetime:
        return datetime(2026, 11, 20, 12, tzinfo=UTC)


class Cenario:
    """Uma pessoa com conta conectada, uma posição de 1.890,00 e as caixinhas do catálogo."""

    def __init__(self, fabrica_de_sessoes) -> None:
        self._fabrica = fabrica_de_sessoes
        self.usuario = Usuario("Ana")
        self.conta = Conta(
            self.usuario.id,
            "corrente",
            Dinheiro(0),
            origem=OrigemDaConta.OPEN_FINANCE,
            id_externo="c1",
        )
        self.caixinhas = {
            nome: DestinacaoCadastrada.criar(self.usuario.id, nome) for nome in ("viagem", "casa")
        }
        with self.uow() as uow:
            uow.usuarios.salvar(self.usuario)
            uow.contas.adicionar(self.conta)
            for caixinha in self.caixinhas.values():
                uow.destinacoes_cadastradas.adicionar(caixinha)
            uow.investimentos.salvar_posicao(
                self.usuario.id,
                InvestimentoExterno(
                    "i1", "CDB Exemplo", "FIXED_INCOME", "CDB", Dinheiro(189000), "{}"
                ),
                HOJE,
            )
            (self.posicao,) = uow.investimentos.listar_posicoes(self.usuario.id)
            uow.commit()

    def uow(self) -> UnidadeDeTrabalhoSqlAlchemy:
        return UnidadeDeTrabalhoSqlAlchemy(self._fabrica)

    def aporte(self, centavos: int, categoria=None, tag: str | None = None):
        movimento = MovimentoDeInvestimento(
            self.conta.id,
            TipoDeMovimento.APORTE,
            Dinheiro(centavos),
            "Aplicação em CDB",
            HOJE,
            categoria=categoria,
        )
        with self.uow() as uow:
            uow.movimentos_de_investimento.adicionar(movimento)
            if tag is not None:
                uow.destinacoes.adicionar(
                    movimento.id, [ParteDeDestinacao(Tag(tag), Dinheiro(centavos))]
                )
            uow.commit()
        return movimento

    def principais(self) -> dict[str, int]:
        with self.uow() as uow:
            partes = uow.destinacoes.principais(self.usuario.id).get(self.posicao.id, {})
            return {str(tag): valor.centavos for tag, valor in partes.items() if valor.centavos}


@pytest.fixture
def cenario(fabrica_de_sessoes):
    return Cenario(fabrica_de_sessoes)


def _destinar(cenario, tag="viagem"):
    return DefinirDestinacoesDoInvestimento(cenario.uow(), Relogio()).executar(
        cenario.usuario.id, cenario.posicao.id, [Destinacao(Tag(tag), 100)]
    )


def _recusas(resultados, erro) -> int:
    return sum(isinstance(r, erro) for r in resultados)


def test_saldo_inicial_repetido_nao_passa_do_valor_da_posicao(cenario, em_paralelo):
    resultados = em_paralelo(
        RepositorioDeDestinacoesSqlAlchemy, "principais", lambda _: _destinar(cenario)
    )

    assert _recusas(resultados, SemValorADestinar) == 3, resultados
    assert cenario.principais() == {"viagem": 189000}


def test_realocacao_repetida_por_principal_move_o_valor_uma_vez(cenario, em_paralelo):
    _destinar(cenario)

    resultados = em_paralelo(
        RepositorioDeDestinacoesSqlAlchemy,
        "principais",
        lambda _: RealocarDestinacao(cenario.uow()).executar(
            cenario.usuario.id,
            cenario.posicao.id,
            "viagem",
            "casa",
            HOJE,
            valor=Dinheiro(189000),
        ),
    )

    assert _recusas(resultados, PrincipalInsuficiente) == 3, resultados
    assert cenario.principais() == {"casa": 189000}


def test_realocacao_repetida_por_fracao_registra_uma_mudanca(cenario, em_paralelo):
    usuario = cenario.usuario.id
    with cenario.uow() as uow:
        assert uow.operacoes.garantir_posicao(usuario, cenario.posicao.id)
        uow.alocacoes.substituir(
            usuario,
            cenario.posicao.id,
            [AlocacaoDeCaixinha(cenario.posicao.id, cenario.caixinhas["viagem"].id, 1000)],
        )
        uow.commit()

    resultados = em_paralelo(
        RepositorioDeAlocacoesSqlAlchemy,
        "listar_da_posicao",
        lambda _: RealocarDestinacao(cenario.uow()).executar(
            usuario, cenario.posicao.id, "viagem", "casa", HOJE, valor=Dinheiro(1000)
        ),
    )

    assert _recusas(resultados, PrincipalInsuficiente) == 3, resultados
    with cenario.uow() as uow:
        assert len(uow.mudancas_de_fracao.listar_da_posicao(usuario, cenario.posicao.id)) == 1


def test_alocacao_repetida_usa_a_parte_sem_caixinha_uma_vez(cenario, em_paralelo):
    usuario = cenario.usuario.id
    with cenario.uow() as uow:
        assert uow.operacoes.garantir_posicao(usuario, cenario.posicao.id)
        uow.operacoes.adicionar(
            usuario,
            Operacao(
                posicao_id=cenario.posicao.id,
                tipo=TipoDeOperacao.COMPRA,
                data=HOJE,
                quantidade=Decimal("1"),
                valor_bruto=Dinheiro(189000),
                origem=OrigemDaOperacao.MANUAL,
            ),
        )
        uow.commit()

    resultados = em_paralelo(
        RepositorioDeAlocacoesSqlAlchemy,
        "listar_da_posicao",
        lambda _: AlocarCaixinha(cenario.uow()).executar(
            usuario, cenario.posicao.id, [Destinacao(Tag("viagem"), 100)]
        ),
    )

    assert _recusas(resultados, SemValorADestinar) == 3, resultados
    with cenario.uow() as uow:
        pesos = [
            a.peso_centavos for a in uow.alocacoes.listar_da_posicao(usuario, cenario.posicao.id)
        ]
    assert pesos == [189000]


def test_um_aporte_so_e_associado_uma_vez(cenario, em_paralelo):
    aporte = cenario.aporte(30000)

    resultados = em_paralelo(
        RepositorioDeMovimentosDeInvestimentoSqlAlchemy,
        "obter",
        lambda i: AssociarMovimentoAoInvestimento(cenario.uow()).executar(
            cenario.usuario.id,
            aporte.id,
            cenario.posicao.id,
            [Destinacao(Tag(f"destino {i}"), 100)],
        ),
    )

    assert _recusas(resultados, MovimentoJaAssociado) == 3, resultados
    assert sum(cenario.principais().values()) == 30000


def test_coberturas_simultaneas_nao_passam_do_valor_da_compra(cenario, em_paralelo):
    for tag in ("viagem", "casa"):
        cenario.aporte(10000, categoria=CategoriaDoGasto.LAZER, tag=tag)
    compra = Gasto(
        cenario.conta.id,
        Dinheiro(10000),
        "Loja Exemplo LTDA",
        HOJE,
        CategoriaDoGasto.LAZER,
    )
    with cenario.uow() as uow:
        uow.gastos.adicionar(compra)
        uow.commit()

    resultados = em_paralelo(
        RepositorioDeCoberturasSqlAlchemy,
        "somar_do_gasto",
        lambda i: AssociarCompraADestinacao(cenario.uow()).executar(
            cenario.usuario.id, compra.id, ("viagem", "casa")[i], Dinheiro(10000)
        ),
        vezes=2,
    )

    assert _recusas(resultados, CoberturaInvalida) == 1, resultados
    with cenario.uow() as uow:
        assert uow.coberturas.somar_do_gasto(compra.id) == Dinheiro(10000)


def test_mesclar_o_mesmo_aporte_ao_mesmo_tempo_grava_um_tratamento(cenario, em_paralelo):
    repetido, mantido = cenario.aporte(30000), cenario.aporte(30000)

    resultados = em_paralelo(
        RepositorioDeTratamentosSqlAlchemy,
        "ativo_do_movimento",
        lambda _: MesclarAporteSemInvestimento(cenario.uow(), Relogio()).executar(
            cenario.usuario.id, repetido.id, mantido.id
        ),
    )

    assert _recusas(resultados, AporteJaTratado) == 3, resultados
    with cenario.uow() as uow:
        assert len(uow.tratamentos.listar(cenario.usuario.id)) == 1


def test_excluir_uma_operacao_e_ligar_uma_taxa_a_ela_nao_deixa_taxa_orfa(cenario, em_paralelo):
    usuario = cenario.usuario.id
    compra = Operacao(
        posicao_id=cenario.posicao.id,
        tipo=TipoDeOperacao.COMPRA,
        data=HOJE,
        quantidade=Decimal("1"),
        valor_bruto=Dinheiro(10000),
        origem=OrigemDaOperacao.MANUAL,
    )
    with cenario.uow() as uow:
        assert uow.operacoes.garantir_posicao(usuario, cenario.posicao.id)
        uow.operacoes.adicionar(usuario, compra)
        uow.commit()

    def agir(indice):
        if indice == 0:
            return ExcluirOperacao(cenario.uow()).executar(usuario, compra.id)
        return LancarOperacaoManual(cenario.uow()).executar(
            usuario,
            cenario.posicao.id,
            TipoDeOperacao.TAXA,
            HOJE,
            Decimal("0"),
            Dinheiro(100),
            operacao_relacionada_id=compra.id,
        )

    resultados = em_paralelo(RepositorioDeOperacoesSqlAlchemy, "listar_da_posicao", agir, vezes=2)

    assert _recusas(resultados, ErroDeDominio) == 1, resultados
    with cenario.uow() as uow:
        operacoes = uow.operacoes.listar_da_posicao(usuario, cenario.posicao.id)
    ids = {o.id for o in operacoes}
    assert all(
        o.operacao_relacionada_id is None or o.operacao_relacionada_id in ids for o in operacoes
    )


def test_aportes_aceitos_ao_mesmo_tempo_abatem_os_dois_do_saldo_inicial(cenario, em_paralelo):
    """O saldo inicial é a foto da posição: cada aporte real já contido nela sai dele."""
    _destinar(cenario)
    transacoes = [
        TransacaoImportada(
            cenario.conta.id,
            f"t{i}",
            date(2026, 11, 1),
            "Aplicação em CDB",
            Dinheiro(30000),
            SentidoDaTransacao.SAIDA,
        )
        for i in range(2)
    ]
    with cenario.uow() as uow:
        for transacao in transacoes:
            uow.transacoes_importadas.adicionar_se_nova(transacao)
        uow.commit()

    resultados = em_paralelo(
        RepositorioDeMovimentosDeInvestimentoSqlAlchemy,
        "saldos_iniciais_do_investimento",
        lambda i: AceitarTransacaoImportada(cenario.uow()).executar(
            cenario.usuario.id,
            transacoes[i].id,
            None,
            [],
            como_investimento=True,
            investimento_id=cenario.posicao.id,
            destinacoes=[Destinacao(Tag("viagem"), 100)],
        ),
        vezes=2,
    )

    assert not any(isinstance(r, ErroDeDominio) for r in resultados), resultados
    assert cenario.principais() == {"viagem": 189000}
    with cenario.uow() as uow:
        iniciais = uow.movimentos_de_investimento.saldos_iniciais_do_investimento(
            cenario.usuario.id, cenario.posicao.id
        )
    assert [m.valor for m in iniciais] == [Dinheiro(129000)]

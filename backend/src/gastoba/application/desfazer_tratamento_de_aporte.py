from uuid import UUID

from gastoba.domain.excecoes import MovimentoNaoDesfazivel, TratamentoNaoEncontrado
from gastoba.domain.portas import Relogio, UnidadeDeTrabalho
from gastoba.domain.transacao_importada import (
    EstadoDaTransacaoImportada,
    MotivoDaTransacaoIgnorada,
    TransacaoImportada,
)
from gastoba.domain.tratamento_de_aporte import TratamentoDeAporte


def _exigir_sem_outra_classificacao(
    uow: UnidadeDeTrabalho,
    usuario_id: UUID,
    transacao: TransacaoImportada,
    tratamento: TratamentoDeAporte,
) -> None:
    """Recusa o desfazer que deixaria a mesma transação valendo duas vezes."""
    outros = [
        *uow.gastos.da_transacao(usuario_id, transacao.id),
        *uow.ganhos.da_transacao(usuario_id, transacao.id),
        *(
            movimento
            for movimento in uow.movimentos_de_investimento.da_transacao(usuario_id, transacao.id)
            if movimento.id != tratamento.movimento_id
        ),
    ]
    # A parte irmã de uma divisão cabe junto no valor; uma classificação nova cobre a transação.
    somado = tratamento.valores_originais["valor_centavos"] + sum(o.valor.centavos for o in outros)
    ignorada_pela_pessoa = (
        transacao.estado == EstadoDaTransacaoImportada.IGNORADA
        and transacao.motivo_ignorada != MotivoDaTransacaoIgnorada.MOVIMENTO_INTERNO_DA_CONTA
    )
    if (
        somado > transacao.valor.centavos
        or ignorada_pela_pessoa
        or uow.transferencias.da_transacao(usuario_id, transacao.id) is not None
        or transacao.id in uow.casamentos.transacoes_casadas(usuario_id)
    ):
        raise MovimentoNaoDesfazivel(
            "A transação deste aporte já recebeu outra classificação. Desfaça-a antes."
        )


class DesfazerTratamentoDeAporte:
    """Restaura o aporte idêntico: ele volta às listas e aos totais e, se a transação foi
    reaberta na aprovação e ainda está pendente, volta a aceita. Recusa se a transação já
    recebeu outra classificação."""

    def __init__(self, unidade_de_trabalho: UnidadeDeTrabalho, relogio: Relogio) -> None:
        self._unidade_de_trabalho = unidade_de_trabalho
        self._relogio = relogio

    def executar(self, usuario_id: UUID, tratamento_id: UUID) -> None:
        with self._unidade_de_trabalho as uow:
            uow.usuarios.bloquear(usuario_id)
            tratamento = uow.tratamentos.obter(usuario_id, tratamento_id)
            if tratamento is None or not tratamento.ativo:
                raise TratamentoNaoEncontrado("Tratamento não encontrado.")
            self._desfazer(uow, usuario_id, tratamento)
            uow.commit()

    def por_movimento(self, usuario_id: UUID, movimento_id: UUID) -> None:
        """Desfaz o tratamento ativo de um aporte, achado pelo movimento."""
        with self._unidade_de_trabalho as uow:
            uow.usuarios.bloquear(usuario_id)
            tratamento = uow.tratamentos.ativo_do_movimento(usuario_id, movimento_id)
            if tratamento is None:
                raise TratamentoNaoEncontrado("Este aporte não tem tratamento para desfazer.")
            self._desfazer(uow, usuario_id, tratamento)
            uow.commit()

    def _desfazer(
        self, uow: UnidadeDeTrabalho, usuario_id: UUID, tratamento: TratamentoDeAporte
    ) -> None:
        origem = tratamento.valores_originais.get("transacao_importada_id")
        transacao = uow.transacoes_importadas.obter(usuario_id, UUID(origem)) if origem else None
        if transacao is not None:
            _exigir_sem_outra_classificacao(uow, usuario_id, transacao, tratamento)
        reaberta = tratamento.aprovado_em is not None
        tratamento.desfeito_em = self._relogio.agora()
        uow.tratamentos.atualizar(usuario_id, tratamento)
        if (
            reaberta
            and transacao is not None
            and (
                transacao.estado == EstadoDaTransacaoImportada.PENDENTE
                or transacao.motivo_ignorada == MotivoDaTransacaoIgnorada.MOVIMENTO_INTERNO_DA_CONTA
            )
        ):
            transacao.reaceitar()
            uow.transacoes_importadas.atualizar_estado(transacao)

from datetime import UTC, datetime, timedelta

import pytest

from gastoba.application.redefinir_senha import RedefinirSenha
from gastoba.application.sair_dos_outros_aparelhos import SairDosOutrosAparelhos
from gastoba.domain.excecoes import UsuarioNaoEncontrado
from gastoba.domain.segredo_de_acesso import SegredoDeAcesso
from gastoba.domain.senha import SenhaEmClaro
from gastoba.domain.sessao import Sessao

TOKEN = "gsess_" + "a" * 43
AGORA = datetime(2026, 11, 1, tzinfo=UTC)


def _semear_sessao(unidade_de_trabalho, usuario_id, hash_do_segredo):
    with unidade_de_trabalho as uow:
        sessao = Sessao(usuario_id, hash_do_segredo, AGORA, AGORA + timedelta(hours=12))
        uow.sessoes.adicionar(sessao)
        uow.commit()


def _ativas(unidade_de_trabalho) -> set[str]:
    return {
        s.hash_do_segredo for s in unidade_de_trabalho.confirmado.sessoes.values() if not s.revogada
    }


def test_sair_dos_outros_aparelhos_mantem_a_sessao_que_pediu(unidade_de_trabalho, semear_usuario):
    ana = semear_usuario()
    bia = semear_usuario(email="bia@x.com")
    atual = SegredoDeAcesso.de_texto(TOKEN).hash_sha256
    _semear_sessao(unidade_de_trabalho, ana.id, atual)
    _semear_sessao(unidade_de_trabalho, ana.id, "b" * 64)
    _semear_sessao(unidade_de_trabalho, bia.id, "c" * 64)

    SairDosOutrosAparelhos(unidade_de_trabalho).executar(ana.id, TOKEN)

    assert _ativas(unidade_de_trabalho) == {atual, "c" * 64}


def test_redefinir_troca_a_senha_e_encerra_todas_as_sessoes_da_pessoa(
    unidade_de_trabalho, hasher, semear_usuario
):
    ana = semear_usuario(senha="senha-correta")
    bia = semear_usuario(email="bia@x.com")
    _semear_sessao(unidade_de_trabalho, ana.id, "a" * 64)
    _semear_sessao(unidade_de_trabalho, bia.id, "c" * 64)

    RedefinirSenha(unidade_de_trabalho, hasher).executar(" ANA@x.com", "senha-nova-123")

    gravado = unidade_de_trabalho.confirmado.usuarios[ana.id]
    assert hasher.verificar(SenhaEmClaro("senha-nova-123"), gravado.senha_hash)
    assert _ativas(unidade_de_trabalho) == {"c" * 64}


def test_redefinir_de_quem_nao_existe_falha_sem_gravar(unidade_de_trabalho, hasher):
    with pytest.raises(UsuarioNaoEncontrado):
        RedefinirSenha(unidade_de_trabalho, hasher).executar("ninguem@x.com", "senha-nova-123")

    assert unidade_de_trabalho.commits == 0

import pytest

from gastoba.application.trocar_senha import TrocarSenha
from gastoba.domain.excecoes import MuitasTentativas, SenhaAtualIncorreta, SenhaInvalida
from gastoba.domain.senha import SenhaEmClaro

TOKEN = "gsess_" + "a" * 43


@pytest.fixture
def trocar(unidade_de_trabalho, hasher, limitador):
    return TrocarSenha(unidade_de_trabalho, hasher, limitador)


def test_troca_a_senha_e_zera_as_tentativas_da_sessao(
    trocar, unidade_de_trabalho, hasher, limitador, semear_usuario
):
    usuario = semear_usuario(senha="senha-correta")

    trocar.executar(usuario.id, TOKEN, "senha-correta", "senha-nova-123")

    gravado = unidade_de_trabalho.confirmado.usuarios[usuario.id]
    assert hasher.verificar(SenhaEmClaro("senha-nova-123"), gravado.senha_hash)
    assert [list(t) for t in limitador.tentativas] == [limitador.zeradas]


def test_senha_atual_errada_conta_a_tentativa_e_nao_grava(
    trocar, unidade_de_trabalho, limitador, semear_usuario
):
    usuario = semear_usuario(senha="senha-correta")

    with pytest.raises(SenhaAtualIncorreta):
        trocar.executar(usuario.id, TOKEN, "senha-errada", "senha-nova-123")

    assert len(limitador.tentativas) == 1
    assert limitador.zeradas == []
    assert unidade_de_trabalho.commits == 0


def test_senha_nova_fora_da_politica_e_bloqueio_recusam_antes_do_hash(
    trocar, hasher, limitador, semear_usuario
):
    usuario = semear_usuario(senha="senha-correta")

    with pytest.raises(SenhaInvalida):
        trocar.executar(usuario.id, TOKEN, "senha-correta", "curta")
    limitador.bloqueado = True
    with pytest.raises(MuitasTentativas):
        trocar.executar(usuario.id, TOKEN, "senha-correta", "senha-nova-123")

    assert hasher.verificacoes == 0

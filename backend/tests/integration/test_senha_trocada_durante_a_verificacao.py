"""Sessão nova e senha nova só valem se a senha conferida ainda for a vigente."""

from datetime import timedelta

import pytest

from gastoba.application.cadastrar_usuario import CadastrarUsuario
from gastoba.application.entrar_com_senha import EntrarComSenha
from gastoba.application.redefinir_senha import RedefinirSenha
from gastoba.application.trocar_senha import TrocarSenha
from gastoba.domain.excecoes import CredenciaisInvalidas, SenhaAtualIncorreta
from gastoba.domain.senha import SenhaEmClaro
from gastoba.infrastructure.persistencia.unidade_de_trabalho import UnidadeDeTrabalhoSqlAlchemy
from gastoba.infrastructure.relogio_do_sistema import RelogioDoSistema
from gastoba.infrastructure.seguranca.gerador_de_segredo_seguro import GeradorDeSegredoSeguro
from gastoba.infrastructure.seguranca.hasher_de_senha_scrypt import HasherDeSenhaScrypt
from gastoba.infrastructure.seguranca.limitador_de_tentativas_em_memoria import (
    LimitadorDeTentativasEmMemoria,
)

EMAIL = "ana@x.com"
ANTIGA = "senha-antiga-1"
TOKEN = "gsess_" + "a" * 43


class HasherInterrompido(HasherDeSenhaScrypt):
    """Roda ``durante`` uma única vez, logo depois de conferir a senha."""

    def __init__(self) -> None:
        super().__init__(n=2, r=1, p=1)
        self.durante = None

    def verificar(self, senha, hash_guardado) -> bool:
        confere = super().verificar(senha, hash_guardado)
        durante, self.durante = self.durante, None
        if durante is not None:
            durante()
        return confere


@pytest.fixture
def hasher():
    return HasherInterrompido()


@pytest.fixture
def uow(fabrica_de_sessoes):
    return lambda: UnidadeDeTrabalhoSqlAlchemy(fabrica_de_sessoes)


@pytest.fixture
def ana(uow, hasher):
    return CadastrarUsuario(uow(), hasher, cadastro_aberto=True).executar("Ana", EMAIL, ANTIGA)


def _limitador():
    return LimitadorDeTentativasEmMemoria(5, timedelta(minutes=15), RelogioDoSistema())


def _entrar(uow, hasher, senha):
    return EntrarComSenha(
        uow(),
        hasher,
        GeradorDeSegredoSeguro(),
        RelogioDoSistema(),
        timedelta(hours=12),
        _limitador(),
    ).executar(EMAIL, senha)


def _senha_vigente(uow, hasher, ana, senha) -> bool:
    with uow() as u:
        guardado = u.usuarios.obter(ana.id).senha_hash
    return HasherDeSenhaScrypt.verificar(hasher, SenhaEmClaro(senha), guardado)


def test_entrar_com_a_senha_trocada_no_meio_recebe_credenciais_invalidas(uow, hasher, ana):
    hasher.durante = lambda: RedefinirSenha(uow(), hasher).executar(EMAIL, "senha-nova-1234")

    with pytest.raises(CredenciaisInvalidas):
        _entrar(uow, hasher, ANTIGA)

    assert _entrar(uow, hasher, "senha-nova-1234").token


def test_trocar_a_senha_ja_trocada_no_meio_recebe_senha_atual_incorreta(uow, hasher, ana):
    hasher.durante = lambda: TrocarSenha(uow(), hasher, _limitador()).executar(
        ana.id, TOKEN, ANTIGA, "senha-da-outra-1"
    )

    with pytest.raises(SenhaAtualIncorreta):
        TrocarSenha(uow(), hasher, _limitador()).executar(
            ana.id, "gsess_" + "b" * 43, ANTIGA, "senha-desta-12"
        )

    assert _senha_vigente(uow, hasher, ana, "senha-da-outra-1")

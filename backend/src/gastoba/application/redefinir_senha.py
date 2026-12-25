from gastoba.domain.email import Email
from gastoba.domain.excecoes import UsuarioNaoEncontrado
from gastoba.domain.portas import HasherDeSenha, UnidadeDeTrabalho
from gastoba.domain.senha import SenhaEmClaro
from gastoba.domain.usuario import Usuario


class RedefinirSenha:
    """Troca a senha sem a atual e termina todas as sessões; só o comando administrativo usa."""

    def __init__(
        self, unidade_de_trabalho: UnidadeDeTrabalho, hasher_de_senha: HasherDeSenha
    ) -> None:
        self._unidade_de_trabalho = unidade_de_trabalho
        self._hasher_de_senha = hasher_de_senha

    def executar(self, email: str, senha: str) -> Usuario:
        nova = SenhaEmClaro(senha)
        with self._unidade_de_trabalho as uow:
            encontrado = uow.usuarios.obter_por_email(Email.de_texto(email))
        if encontrado is None:
            raise UsuarioNaoEncontrado("Usuário não encontrado.")
        hash_novo = self._hasher_de_senha.hashear(nova)
        # O hash é lento e roda sem trava. Com a trava, um login em curso ou grava antes (e é
        # encerrado aqui) ou já encontra a senha nova.
        with self._unidade_de_trabalho as uow:
            uow.usuarios.bloquear(encontrado.id)
            usuario = uow.usuarios.obter(encontrado.id)
            if usuario is None:
                raise UsuarioNaoEncontrado("Usuário não encontrado.")
            usuario.senha_hash = hash_novo
            uow.usuarios.salvar(usuario)
            uow.sessoes.revogar_do_usuario(usuario.id)
            uow.commit()
        return usuario

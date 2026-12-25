from uuid import UUID

from gastoba.domain.excecoes import NaoAutenticado, SenhaAtualIncorreta, SenhaInvalida
from gastoba.domain.portas import HasherDeSenha, LimitadorDeTentativas, UnidadeDeTrabalho
from gastoba.domain.segredo_de_acesso import SegredoDeAcesso
from gastoba.domain.senha import SenhaEmClaro


class TrocarSenha:
    """A própria pessoa troca a senha; as outras sessões dela terminam, a que pediu continua."""

    def __init__(
        self,
        unidade_de_trabalho: UnidadeDeTrabalho,
        hasher_de_senha: HasherDeSenha,
        limitador_de_tentativas: LimitadorDeTentativas,
    ) -> None:
        self._unidade_de_trabalho = unidade_de_trabalho
        self._hasher_de_senha = hasher_de_senha
        self._limitador_de_tentativas = limitador_de_tentativas

    def executar(self, usuario_id: UUID, token: str, senha_atual: str, senha_nova: str) -> None:
        nova = SenhaEmClaro(senha_nova)
        sessao_atual = SegredoDeAcesso.de_texto(token).hash_sha256
        # Por sessão, não por pessoa: os erros numa sessão não impedem a troca pelas outras.
        chave = f"troca-de-senha:{sessao_atual}"
        self._limitador_de_tentativas.registrar_tentativa({chave: 1})
        try:
            atual = SenhaEmClaro(senha_atual)
        except SenhaInvalida:
            raise SenhaAtualIncorreta() from None
        with self._unidade_de_trabalho as uow:
            usuario = uow.usuarios.obter(usuario_id)
        if usuario is None or usuario.senha_hash is None:
            raise NaoAutenticado()
        if not self._hasher_de_senha.verificar(atual, usuario.senha_hash):
            raise SenhaAtualIncorreta()
        hash_novo = self._hasher_de_senha.hashear(nova)
        # Os dois hashes são lentos e rodam sem trava: a senha nova só é gravada, em outra unidade
        # de trabalho, se a conferida ainda for a vigente.
        with self._unidade_de_trabalho as uow:
            uow.usuarios.bloquear(usuario_id)
            vigente = uow.usuarios.obter(usuario_id)
            if vigente is None or vigente.senha_hash != usuario.senha_hash:
                raise SenhaAtualIncorreta()
            vigente.senha_hash = hash_novo
            uow.usuarios.salvar(vigente)
            uow.sessoes.revogar_do_usuario(usuario_id, exceto=sessao_atual)
            uow.commit()
        self._limitador_de_tentativas.zerar(chave)

from uuid import UUID

from gastoba.domain.portas import UnidadeDeTrabalho
from gastoba.domain.segredo_de_acesso import SegredoDeAcesso


class SairDosOutrosAparelhos:
    def __init__(self, unidade_de_trabalho: UnidadeDeTrabalho) -> None:
        self._unidade_de_trabalho = unidade_de_trabalho

    def executar(self, usuario_id: UUID, token: str) -> None:
        """Revoga todas as sessões da pessoa, menos a do ``token``."""
        with self._unidade_de_trabalho as uow:
            uow.sessoes.revogar_do_usuario(
                usuario_id, exceto=SegredoDeAcesso.de_texto(token).hash_sha256
            )
            uow.commit()

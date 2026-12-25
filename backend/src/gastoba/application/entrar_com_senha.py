from dataclasses import dataclass
from datetime import datetime, timedelta

from gastoba.domain.email import Email
from gastoba.domain.excecoes import CredenciaisInvalidas, EmailInvalido, SenhaInvalida
from gastoba.domain.origem_de_acesso import normalizar_origem
from gastoba.domain.portas import (
    GeradorDeSegredo,
    HasherDeSenha,
    LimitadorDeTentativas,
    Relogio,
    UnidadeDeTrabalho,
)
from gastoba.domain.segredo_de_acesso import SegredoDeAcesso
from gastoba.domain.senha import SenhaEmClaro
from gastoba.domain.sessao import Sessao

# O limite curto é do par e-mail + origem: os erros de um par não bloqueiam o mesmo e-mail em outra
# origem nem outro e-mail na mesma rede. Origem e e-mail sozinhos têm tetos folgados.
FOLGA_DO_PAR = 1
FOLGA_DA_ORIGEM = 5
FOLGA_DO_EMAIL = 20


@dataclass(frozen=True, slots=True)
class SessaoIniciada:
    """Resultado do login: o token em claro existe só aqui, para ser entregue à pessoa."""

    token: SegredoDeAcesso
    expira_em: datetime


class EntrarComSenha:
    def __init__(
        self,
        unidade_de_trabalho: UnidadeDeTrabalho,
        hasher_de_senha: HasherDeSenha,
        gerador_de_segredo: GeradorDeSegredo,
        relogio: Relogio,
        duracao_da_sessao: timedelta,
        limitador_de_tentativas: LimitadorDeTentativas,
    ) -> None:
        self._unidade_de_trabalho = unidade_de_trabalho
        self._hasher_de_senha = hasher_de_senha
        self._gerador_de_segredo = gerador_de_segredo
        self._relogio = relogio
        self._duracao_da_sessao = duracao_da_sessao
        self._limitador_de_tentativas = limitador_de_tentativas

    def executar(self, email: str, senha: str, origem: str | None = None) -> SessaoIniciada:
        """Abre uma sessão; ``CredenciaisInvalidas``, sempre igual, para qualquer falha.

        Cada tentativa conta para o par e-mail e ``origem`` (ex.: o IP de quem chama) e, com
        folga, para cada um dos dois; acima do limite, ``MuitasTentativas`` antes de qualquer hash.
        """
        try:
            email_do_usuario: Email | None = Email.de_texto(email)
        except EmailInvalido:
            email_do_usuario = None
        if origem is not None:
            origem = normalizar_origem(origem)
        chave_do_par = None
        folgas: dict[str, int] = {}
        if email_do_usuario is not None:
            chave_do_par = f"par:{email_do_usuario.valor}|{origem or ''}"
            folgas[chave_do_par] = FOLGA_DO_PAR
            folgas[f"email:{email_do_usuario.valor}"] = FOLGA_DO_EMAIL
        if origem is not None:
            folgas[f"origem:{origem}"] = FOLGA_DA_ORIGEM
        self._limitador_de_tentativas.registrar_tentativa(folgas)

        sessao_iniciada = self._entrar(email_do_usuario, senha)

        # Sucesso: o par volta a ter todas as tentativas; o e-mail e a origem só não perdem esta.
        for chave in folgas:
            if chave == chave_do_par:
                self._limitador_de_tentativas.zerar(chave)
            else:
                self._limitador_de_tentativas.descontar(chave)
        return sessao_iniciada

    def _entrar(self, email_do_usuario: Email | None, senha: str) -> SessaoIniciada:
        if email_do_usuario is None:
            # O formato não revela se o e-mail existe; recusa sem gastar o hash.
            raise CredenciaisInvalidas()
        try:
            senha_em_claro = SenhaEmClaro(senha)
        except SenhaInvalida:
            raise CredenciaisInvalidas() from None
        with self._unidade_de_trabalho as uow:
            usuario = uow.usuarios.obter_por_email(email_do_usuario)
        if usuario is None or usuario.senha_hash is None:
            # Mesmo custo de uma verificação real, para o tempo não revelar o e-mail.
            self._hasher_de_senha.verificar_falso(senha_em_claro)
            raise CredenciaisInvalidas()
        if not self._hasher_de_senha.verificar(senha_em_claro, usuario.senha_hash):
            raise CredenciaisInvalidas()
        token = SegredoDeAcesso.de_sessao(self._gerador_de_segredo.gerar())
        agora = self._relogio.agora()
        sessao = Sessao(
            usuario_id=usuario.id,
            hash_do_segredo=token.hash_sha256,
            criada_em=agora,
            expira_em=agora + self._duracao_da_sessao,
        )
        # A conferência é lenta e roda sem trava: a sessão só é gravada, em outra unidade de
        # trabalho, se a senha conferida ainda for a vigente.
        with self._unidade_de_trabalho as uow:
            uow.usuarios.bloquear(usuario.id)
            vigente = uow.usuarios.obter(usuario.id)
            if vigente is None or vigente.senha_hash != usuario.senha_hash:
                raise CredenciaisInvalidas()
            uow.sessoes.adicionar(sessao)
            uow.commit()
        return SessaoIniciada(token=token, expira_em=sessao.expira_em)

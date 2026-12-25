import { type FormEvent, useEffect, useId, useRef, useState } from "react";

import { ErroDaApiCliente } from "../../api/cliente";
import { sairDosOutrosAparelhos, trocarSenha } from "../../api/sessao";
import { useMutacao } from "../../api/useConsulta";
import type { MensagemDoAviso } from "../Aviso/Aviso";
import { Botao } from "../Botao/Botao";
import { CampoDeTexto } from "../Campo/CampoDeTexto";
import { Cartao } from "../Cartao/Cartao";
import { DialogoDeConfirmacao } from "../DialogoDeConfirmacao/DialogoDeConfirmacao";
import { Titulo } from "../Titulo/Titulo";
import estilos from "./SecaoDeAcesso.module.css";

type Propriedades = {
  aoAvisar: (tipo: MensagemDoAviso["tipo"], texto: string) => void;
  /** Toda falha das duas ações (a página pisca o olho e avisa quando não há resposta). */
  aoFalhar: (erro: unknown) => void;
};

type ErrosDoAcesso = { atual?: string; nova?: string; confirmacao?: string; geral?: string };

const MENSAGEM_SENHAS_DIFERENTES = "As senhas não são iguais.";

/** Onde mostrar o erro da API; sem resposta do servidor fica com o aviso da página. */
function errosDaApi(erro: unknown): ErrosDoAcesso {
  if (!(erro instanceof ErroDaApiCliente) || erro.codigo === "sem_resposta") return {};
  if (erro.codigo === "senha_atual_incorreta") {
    return { atual: "A senha atual não confere. Digite de novo." };
  }
  if (erro.codigo === "senha_invalida") return { nova: erro.mensagem };
  return { geral: erro.mensagem };
}

/**
 * Perfil, painel "Senha e aparelhos": trocar a senha (que tira os outros aparelhos da conta) e
 * sair deles sem trocá-la. As senhas não ficam no estado do React: são lidas dos campos no envio,
 * e apagadas só quando a troca dá certo.
 */
export function SecaoDeAcesso({ aoAvisar, aoFalhar }: Propriedades) {
  const trocar = useMutacao(trocarSenha);
  const sair = useMutacao(sairDosOutrosAparelhos);
  const [senhasDiferentes, definirSenhasDiferentes] = useState(false);
  const [confirmando, definirConfirmando] = useState(false);
  const idTitulo = useId();
  const formulario = useRef<HTMLFormElement>(null);
  const campoAtual = useRef<HTMLInputElement>(null);
  const campoNova = useRef<HTMLInputElement>(null);
  const campoConfirmacao = useRef<HTMLInputElement>(null);

  const erros: ErrosDoAcesso = senhasDiferentes
    ? { confirmacao: MENSAGEM_SENHAS_DIFERENTES }
    : errosDaApi(trocar.erro);
  const erroAoSair = errosDaApi(sair.erro).geral;

  // A função mais recente numa ref: cada erro novo avisa uma vez só.
  const avisarFalha = useRef(aoFalhar);
  useEffect(() => {
    avisarFalha.current = aoFalhar;
  });
  useEffect(() => {
    if (trocar.erro === null) return;
    avisarFalha.current(trocar.erro);
    const { atual, nova } = errosDaApi(trocar.erro);
    if (atual) campoAtual.current?.focus();
    else if (nova) campoNova.current?.focus();
  }, [trocar.erro]);
  useEffect(() => {
    if (sair.erro !== null) avisarFalha.current(sair.erro);
  }, [sair.erro]);

  async function enviar(evento: FormEvent<HTMLFormElement>): Promise<void> {
    evento.preventDefault();
    const senha_atual = campoAtual.current?.value ?? "";
    const senha_nova = campoNova.current?.value ?? "";
    const diferentes = senha_nova !== (campoConfirmacao.current?.value ?? "");
    definirSenhasDiferentes(diferentes);
    if (diferentes) {
      campoConfirmacao.current?.focus();
      return;
    }
    if (!(await trocar.executar({ senha_atual, senha_nova }))) return;
    formulario.current?.reset();
    aoAvisar("confirmacao", "Senha trocada. Os outros aparelhos saíram da conta.");
  }

  async function sairDosOutros(): Promise<void> {
    const saiu = await sair.executar(undefined);
    definirConfirmando(false);
    if (saiu) aoAvisar("confirmacao", "Os outros aparelhos saíram da conta.");
  }

  return (
    <Cartao aria-labelledby={idTitulo}>
      <div className={estilos.painel}>
        <Titulo nivel="secao" id={idTitulo}>
          Senha e aparelhos
        </Titulo>
        <p className={estilos.explicacao}>
          Trocar a senha também tira os outros aparelhos da conta. As chaves de API continuam
          valendo.
        </p>
        <form
          ref={formulario}
          className={estilos.formulario}
          onSubmit={enviar}
          aria-label="Trocar senha"
          noValidate
        >
          <CampoDeTexto
            ref={campoAtual}
            rotulo="Senha atual"
            tipo="password"
            autoComplete="current-password"
            erro={erros.atual}
          />
          <CampoDeTexto
            ref={campoNova}
            rotulo="Nova senha"
            tipo="password"
            autoComplete="new-password"
            ajuda="De 10 a 128 caracteres."
            erro={erros.nova}
          />
          <CampoDeTexto
            ref={campoConfirmacao}
            rotulo="Confirme a nova senha"
            tipo="password"
            autoComplete="new-password"
            erro={erros.confirmacao}
          />
          {erros.geral && (
            <p role="alert" className={estilos.erro}>
              {erros.geral}
            </p>
          )}
          <Botao type="submit" variante="primario" className={estilos.acao} ocupado={trocar.pendente}>
            Trocar senha
          </Botao>
        </form>
        <div className={estilos.outros}>
          <p className={estilos.explicacao}>
            Tira os outros aparelhos da conta sem trocar a senha.
          </p>
          {erroAoSair && (
            <p role="alert" className={estilos.erro}>
              {erroAoSair}
            </p>
          )}
          <Botao
            variante="secundario"
            className={estilos.acao}
            ocupado={sair.pendente}
            onClick={() => definirConfirmando(true)}
          >
            Sair dos outros aparelhos
          </Botao>
        </div>
      </div>
      <DialogoDeConfirmacao
        aberto={confirmando}
        titulo="Sair dos outros aparelhos?"
        descricao="Os outros aparelhos vão precisar entrar de novo. Este continua na conta."
        rotuloDaAcao="Sair dos outros aparelhos"
        pendente={sair.pendente}
        aoCancelar={() => definirConfirmando(false)}
        aoConfirmar={() => void sairDosOutros()}
      />
    </Cartao>
  );
}

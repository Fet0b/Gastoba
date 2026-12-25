# Plano: robustez de escrita, acesso e importação

## Objetivo

Manter valores corretos quando há pedidos simultâneos, dar à pessoa controle sobre a senha e os aparelhos, conferir o que chega do provedor bancário antes de gravar e endurecer as respostas da API.

## Comportamento esperado

- Uma transação importada é tratada uma só vez; os demais pedidos recebem 409 sem gravar nada. Escritas de investimento e de recorrência que dependem do que leram são avaliadas uma de cada vez por pessoa.
- Lançar gasto ou ganho e excluir a conta não se atropelam: quem perde a vez responde que a conta não existe.
- Aporte excluído, mesclado ou mantido numa mescla só tem a classificação desfeita ou trocada depois de desfeito o tratamento; antes disso, 409.
- A pessoa troca a senha e sai dos outros aparelhos pelo Perfil; o comando `redefinir-senha` atende quem a perdeu.
- O limite de login conta pelo par de e-mail e endereço, com teto de 5 vezes para um endereço e de 20 vezes para um e-mail.
- O cadastro pela API recusa o e-mail do dono da importação.
- Só é movimento interno da conta a descrição feita de palavras do banco, sem sinal de terceiro. Na dúvida, a transação fica pendente; ignorada, ela pode voltar à caixa de entrada.
- Registro do provedor malformado, fora de faixa ou sem id utilizável é descartado; quantidade fora de faixa vale como ausente; a falha de uma conta não impede as seguintes.
- Texto livre com caractere de controle e data fora do calendário recebem 422.
- Toda resposta da API, inclusive o erro interno, leva `Cache-Control: no-store` e cabeçalhos de segurança; os arquivos de `/docs` e `/redoc` têm versão fixa e hash conferido pelo navegador.

## Decisões

- **Uma trava por pessoa** (`RepositorioDeUsuarios.bloquear`, um `UPDATE` sem efeito), chamada antes da primeira leitura. Alternativa: `BEGIN IMMEDIATE` em toda unidade de trabalho, que serializaria também as leituras.
- **Caixa de entrada por estado lido**: o estado só é gravado sobre o que a unidade de trabalho leu.
- **Nada de trava durante trabalho lento** (hash de senha, chamada ao provedor): senha e sessão são conferidas numa unidade de trabalho e gravadas em outra.
- **Limitador cheio**: sai primeiro a chave mais antiga não bloqueada; se só há bloqueadas, a chave nova recebe 429.
- **Proxy declarado pela instalação** (`FORWARDED_ALLOW_IPS`), em vez de fixado na imagem.
- **Terceiro sem guardar o dado**: o adaptador informa só um sim ou não.
- Sem dependência nova e sem migration.

## Critérios de aceite

1. Pedidos simultâneos sobre a mesma transação, investimento ou recorrência não duplicam lançamentos.
2. Trocar a senha encerra as outras sessões e mantém as chaves de API.
3. Falhas de um endereço não bloqueiam o mesmo e-mail em outro, até o teto do e-mail.
4. Uma transação com terceiro aparece na caixa de entrada.
5. Um registro ruim do provedor não interrompe a sincronização dos demais.
6. `pytest`, `ruff check`, `ruff format --check`, `npm run tipos`, `npm test` e `npm run build`.

## O que muda para quem atualiza a instalação

- Reconstrua as imagens da API e do frontend. Não há migration.
- **Com um proxy na frente da API** (inclusive o nginx do `frontend/` em outro contêiner), defina `FORWARDED_ALLOW_IPS` com o endereço ou a faixa dele. O padrão passou a ser `127.0.0.1`; sem a variável, todas as pessoas contam como uma só origem no limite de login. Veja [SECURITY.md](../SECURITY.md).
- Com outro proxy fazendo o TLS na frente do nginx, ajuste o `real_ip` e envie o `Strict-Transport-Security` nele.
- Se o cadastro já esteve aberto, confira de quem é a conta com o e-mail do dono da importação.

## Limitações

- O sinal de nome, documento ou estabelecimento não é guardado. Ao desfazer o tratamento de um aporte, ou no comando `corrigir-espelhos-da-conta-investimentos` (manual, simulação por padrão), só o tipo da operação indica terceiro; um movimento assim ignorado pode ser restaurado.
- O limitador de login vive na memória e vale para uma réplica.
- Depois de confirmada uma mescla de aportes, a tela não oferece o caminho para desfazer o tratamento, que é pedido antes de desfazer a classificação.
- Excluir uma conta manual com aportes antigos ainda responde erro interno, sem apagar nada.

## Resultados (25/12/2026)

- Backend: `pytest` com 3082 testes aprovados; `ruff check` e `ruff format --check` sem achados.
- Frontend (Node 24.24.0; o `.nvmrc` pede 24.21.0): `npm run tipos` e `npm run build` aprovados. `npm test`: 2226 aprovados e 6 reprovados, em `sistemaVisual` e `identificacaoDaConta`; os mesmos 6, com os mesmos achados, ocorrem sem esta mudança.
- Ajustes que a verificação exigiu: as guardas do contêiner deixaram de ler arquivos de compose que este repositório não publica, e dois testes do frontend passaram a preencher os campos atuais dos tipos.
- Revisão visual do Perfil, das transações ignoradas e das recusas em 1366 e 390 px, na simulação: aprovada.
- Não verificado: os E2E, Docker, os E2E do ambiente de teste e as páginas `/docs` e `/redoc` num navegador.

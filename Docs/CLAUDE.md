# Instruções de desenvolvimento

Leia a [constituição](CONSTITUICAO.md) e as [instruções do repositório](../AGENTS.md).

Use português para conceitos de negócio, mantenha a arquitetura em camadas e não utilize ponto flutuante para dinheiro. As dependências e runtimes estão travados nos arquivos de cada pacote. As variáveis disponíveis estão nos arquivos `.env.example`. Testes de integrações externas não usam serviços reais.

Mudanças não triviais seguem especificação, plano em `plans/`, testes, implementação e verificação. A cópia pública não contém infraestrutura nem rotinas de deploy da instalação particular.

## Escrita, acesso e importação

- **Uma escrita por vez, por pessoa**: o SQLite só abre a transação na primeira escrita, então o que se lê antes dela pode estar vencido. Todo caso de uso que lê e depois grava investimento, recorrência, desfazer ou reclassificar chama `uow.usuarios.bloquear(usuario_id)` **antes da primeira leitura**; caso de uso novo desse tipo também chama. Não segure a trava durante hash de senha nem chamada ao provedor.
- **Caixa de entrada**: `atualizar_estado` só grava sobre o estado que a unidade de trabalho leu; senão, 409.
- **Login**: o limitador usa três chaves por tentativa: o par e-mail e origem (`GASTOBA_TENTATIVAS_DE_LOGIN`), a origem sozinha (5 vezes) e o e-mail sozinho (20 vezes). A origem é o endereço normalizado (`domain/origem_de_acesso.py`: IPv6 vira a rede /64). Vive na memória, então só vale com uma réplica.
- **Proxy**: a imagem só aceita `X-Forwarded-For` de quem estiver em `FORWARDED_ALLOW_IPS` (lida pelo Uvicorn; padrão `127.0.0.1`).
- **Senha**: sessão e senha novas só são gravadas, em outra unidade de trabalho e com a trava da pessoa, se a senha conferida ainda for a vigente. O cadastro público recusa o e-mail do dono da importação como e-mail em uso.
- **Respostas**: toda resposta da API leva `Cache-Control: no-store` e os cabeçalhos de segurança (`api/cabecalhos.py`); no nginx, os dele substituem os da API. Os arquivos de `/docs` e `/redoc` têm versão fixa e hash conferido.
- **Movimento interno da conta**: só a descrição feita de palavras do banco (`_PALAVRAS_DO_BANCO`, em `natureza_do_movimento.py`, espelhada na simulação) e de números, sem sinal de terceiro. Na dúvida fica pendente; é restaurável, e restaurado pode ser gasto ou ganho.
- **Dados do provedor**: registro malformado ou fora de faixa é descartado na entrada; a falha de uma conta não impede as seguintes.


# Esteira de agentes — regras comuns

Lido por todo agente da esteira antes de começar. O plano visual está em
https://claude.ai/artifact/8YJxDe98LohoVtCsywmD6u.

## O fluxo

1. **Tarefa no Jira** — o usuário traz os requisitos, o Claude principal escreve a tarefa `BP-nn`.
2. **Design** (`designer`) — só tela nova. Duas versões; o usuário escolhe.
3. **Contrato** — o Claude principal, nunca um agente. Rotas, campos, quem valida o quê.
4. **Front e back** (`dev-front`, `dev-back`) — em paralelo, do mesmo contrato.
5. **Teste** (`tester`) — agente que não escreveu o código.
6. **QA** (`qa`) — agente que não escreveu nem testou.
7. **Entrega** (`video`) — vídeo narrado; depois o usuário commita, e o Claude principal empurra o branch e move o Jira.

Reprovar em 5 ou 6 devolve à estação 4, não ao usuário. Não se pula estação.

## As estações em detalhe

| # | Papel | Ferramenta | Entrega | Portão |
|---|---|---|---|---|
| 1 | Tarefa | Claude principal + usuário | `BP-nn` no Jira: objetivo, contexto, alterações, decisões e porquês, critérios de aceite, cenários | o usuário confirma que a tarefa descreve o que ele quis |
| 2 | `designer` | skill `design-taste-frontend` (em `~/.claude/skills`, é skill e não plugin) | duas versões em captura de desktop e celular: uma nas convenções do app, outra proposta pela skill | `lint.mjs` e `inspect.mjs` da skill nas duas (contraste, tamanho de texto, estado vazio); contraste abaixo de 4,5:1 é defeito e se corrige antes de chegar ao usuário; a esteira para até ele escolher |
| 3 | Contrato | Claude principal | rotas, formato de resposta, nomes de campo, quem valida o quê | nunca delegado |
| 4 | `dev-front`, `dev-back` | skill `ponytail` (em `~/.claude/skills`, só as skills, sem os hooks do plugin), um agente por lado (mais de um se a tarefa tiver partes independentes); o agente carrega a skill com `/ponytail` antes de começar | código no branch da tarefa, sem commit, com os testes da própria camada | back: lint 10.00 sem mensagem e unitários; front: `build` e `eslint` limpos. O e2e do back espera a vez (ver abaixo) |
| 5 | `tester` | pytest + bateria de mutação (hoje 18 mutações escolhidas à mão) | veredito por fluxo com os valores conferidos e placar da mutação | suíte verde não basta: mutação sobrevivente sem explicação bloqueia |
| 6 | `qa` | leitura do diff inteiro | achados com arquivo e linha, cada um confirmado executando | procura cobertura enfraquecida, teste apagado, código morto, duplicação nova, segredo esquecido |
| 7 | `video` | playwright + edge-tts | MP4 narrado, com legenda, painel do banco antes e depois de cada escrita e placar de veredito | asserção que falha aparece em vermelho no vídeo |

Depois do vídeo, o usuário commita. Com o commit feito, o Claude principal (com autorização do usuário) empurra o branch do back para o fork e
abre o PR, empurra o front direto na `main` e move a tarefa para `REVISÃO/TESTES`. Merge é sempre do usuário.

Ferramentas previstas para trocar o SonarQube Community nas estações 5 e 6: `mutmut` (mutação na suíte
inteira, em vez das 18 manuais), `gitleaks` (segredos), `pip-audit` (dependências vulneráveis) e `bandit`
(análise de segurança do Python).

## Repositórios

| | caminho | branch base |
|---|---|---|
| back | `C:\Estudos\Battlezone\battlezone-api` | `greffx/main` (remote `greffx` = Greffx/battlezone-api, canônico) |
| front | `C:\Estudos\Battlezone\FrontEnd` | `main` |

O `origin` do back é o fork do usuário e fica atrasado; nunca parta dele.

## O que nenhum agente faz

- **Commit** — nunca, nem o Claude principal. O trabalho fica no branch da tarefa, sem commit, e quem commita é
  o usuário.
- **Push, PR, merge** — nunca. Criar o branch é seu; push e PR são do Claude principal, com autorização do
  usuário e depois do commit dele.
- **Trocar de branch no fim** — deixe no branch da tarefa.
- **Migration, banco de produção** — nunca, a menos que o briefing mande. Produção nunca.
- **`Co-Authored-By`** nos commits — o usuário não quer.
- **Afrouxar asserção para passar** — se uma asserção falha, o resultado é a falha.

## Commits

Feitos pelo usuário. Nenhum agente nem o Claude principal roda `git commit`, `git commit --amend` ou
`git stash`; ao fim de cada estação, a mudança fica no working tree do branch da tarefa e a entrega diz
quais arquivos mudaram. O formato que o usuário usa: português, prefixo `BP-nn`, sem `Co-Authored-By`.
Código, docstrings e nomes em inglês; documentação, commits e texto de interface em português.

## Rodar o back

```
.venv\Scripts\python.exe -m pylint src tests/unit/* tests/e2e/*   → 10.00/10 e NENHUMA mensagem
.venv\Scripts\python.exe -m pytest tests/unit -q
set -a; . ./.env; set +a   ← antes do e2e, sempre
.venv\Scripts\python.exe -m pytest tests/e2e -q
```

**Sem carregar o `.env`, todos os e2e pulam em silêncio e a saída diz "passed".** Se aparecer `185 skipped`,
não foi testado nada. Na CI o e2e também pula (o runner não tem Postgres): verde lá não é prova.

## Túnel do usuário — não mexer

`https://venture-hugo-hamilton-bow.trycloudflare.com` fica aberto para o colega do usuário ver o trabalho. Ele serve
o Vite em **127.0.0.1:5847** (worktree `C:\Estudos\Battlezone\wt\bp46-front`, commit `44b93b3`) e o uvicorn em
**127.0.0.1:8847** — este também exposto direto em `https://barn-fever-resolved-bin.trycloudflare.com` (Swagger em
`/docs`, para o usuário mostrar o back na faculdade). Nenhum agente derruba esses processos, usa essas portas ou muda o branch/commit do worktree
`bp46-front`. Dados de teste no banco de dev nunca apagam o que não têm o prefixo do próprio agente.

## Coisas que já custaram caro

- **Merge sem conflito não é verificação.** Seis PRs entraram sem um conflito de texto e a main quebrou em
  22 testes. Depois de merge ou rebase que toque teste, a pipeline roda inteira de novo.
- **Resolver conflito tomando um lado inteiro do arquivo apaga coisa em silêncio.** Já sumiu uma função e uma
  classe de 92 linhas assim. Confira por `pytest --collect-only -q` que todo nome de teste que existia continua
  existindo ou foi removido de propósito.
- **Limpeza de dado por filtro frouxo.** Um `LIKE '%teste%'` casou com os torneios reais do usuário. Use
  prefixo literal único, tire retrato antes, imprima o que vai apagar e confira antes de apagar.
- **O e2e roda um por vez no banco de desenvolvimento, coordenado pelo Claude principal.** Na madrugada de 23/10,
  agentes rodando e2e em paralelo foram mortos pelo limite de uso no meio da suíte. Processo morto não roda a limpeza:
  a loja de teste ficou renomeada, sobraram torneios e dois jogadores ficaram com pontos órfãos — 15 testes falhando
  por estado, não por código. Agentes de desenvolvimento e de teste rodam lint e unitários; o e2e espera a vez.
- **Ensaio também cria dado de verdade.** `DRY=1` desliga a gravação, não a corrida.
- **Vídeo sempre em português.** Voz `pt-BR-FranciscaNeural`, nunca uma `Multilingual`: ela troca de idioma sozinha
  no meio do vídeo, até em frase de português puro.
- **O contrato errado vira dois agentes errados.** Se o contrato do briefing estiver errado ou for impossível
  (ex.: coluna `VARCHAR(10)` não cabe o valor pedido), **pare e relate** — não improvise um valor.

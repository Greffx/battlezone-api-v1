# BattleZone API

Padrões de código e camadas: [CLAUDE.md](CLAUDE.md). Rodar a API, o lint e os testes:
`pipenv run local-start`, `pipenv run lint`, `pipenv run test-unit` e `pipenv run test-e2e`
(o e2e precisa do `.env` carregado e de um Postgres migrado; sem isso ele pula em silêncio).

## Catálogo de cartas de Pokémon (job)

A busca de cartas de Pokémon responde só do banco quando o catálogo inteiro está lá, em `pt` e em `en`
(tabela `card_catalog`, uma linha por jogo e idioma). Quem preenche é o job
`src/jobs/sync_pokemon_catalog.py`, que baixa tudo do TCGdex (só os endereços das imagens, nunca as
imagens) e grava em `card` por upsert. Sem catálogo completo a busca continua indo ao TCGdex, como antes.

### Rodar à mão

Da raiz do repositório, com o ambiente da API (venv ativa) e as variáveis do `.env` carregadas
(`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`):

```bash
set -a; . ./.env; set +a
python src/jobs/sync_pokemon_catalog.py            # só sincroniza se a última carga completa de algum idioma tem 15 dias ou mais, ou não existe
python src/jobs/sync_pokemon_catalog.py --force    # ignora os 15 dias e baixa tudo de novo
```

No Windows (PowerShell), carregue o `.env` do seu jeito e rode
`.venv\Scripts\python.exe src\jobs\sync_pokemon_catalog.py --force`.

- Uma carga completa faz 5 requisições ao TCGdex (3 páginas de GraphQL em `en`, mais a página vazia que encerra, e 1 lista REST em `pt`) e leva
  cerca de 30 segundos, quase todos gravando no banco. Deixa uns 33 mil cartas em `card`.
- O código de saída é `0` quando sincronizou, quando o catálogo estava recente e quando outra execução já
  estava rodando (o job sai sem fazer nada), e `1` em qualquer falha.
- Uma execução por vez: o job pega um `pg_try_advisory_lock`; se não conseguir, registra no log e sai.
- Um idioma que volta vazio, ou com menos da metade das cartas da carga anterior, não é registrado: o
  job sai com `1`, o catálogo antigo segue valendo e o dia seguinte tenta de novo. A paginação do `en` só
  termina na página vazia (no máximo 50 páginas).
- Se falhar no meio, o que já foi gravado fica, mas o idioma que não terminou não é registrado em
  `card_catalog`. Enquanto algum idioma faltar, a busca de Pokémon volta a usar a API, e a próxima execução
  refaz tudo (é upsert, então rodar de novo não duplica nada).
- Para ver quando foi a última carga:
  `SELECT * FROM card_catalog;` (o `synced_at` e quantas cartas cada idioma tem).

### Em produção

O deploy (`.github/workflows/workflow.yml`, passo "Instalar o cron do catálogo de Pokémon") instala no
crontab do usuário `ubuntu` uma linha que roda o job **todo dia às 04:17** do relógio do servidor, com a venv
e o `.env` da API, gravando em `/home/ubuntu/projeto/battlezone-api/logs/catalog.log`. Como o job só trabalha
quando a última carga tem 15 dias ou mais, na maioria das madrugadas ele só registra "up to date" e sai. A
primeira carga acontece na madrugada seguinte ao deploy, e uma falha é refeita no dia seguinte. A linha leva
o comentário `# battlezone-pokemon-catalog`, e é por ele que o deploy troca a linha sem duplicar e sem tocar
nas outras.

Para rodar na hora no servidor: `cd /home/ubuntu/projeto/battlezone-api && set -a && . ./.env && set +a &&
venv/bin/python src/jobs/sync_pokemon_catalog.py --force`.

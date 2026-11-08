# BattleZone API

Padrões de código e camadas: [CLAUDE.md](CLAUDE.md). Rodar a API, o lint e os testes:
`pipenv run local-start`, `pipenv run lint`, `pipenv run test-unit` e `pipenv run test-e2e`
(o e2e precisa do `.env` carregado e de um Postgres migrado; sem isso ele pula em silêncio).

## Catálogo de cartas dos sete jogos (job)

A busca de cartas responde só do banco quando o catálogo inteiro do jogo está lá, em todos os idiomas que o
catálogo dele tem (tabela `card_catalog`, uma linha por jogo e idioma). Quem preenche é o job
`src/jobs/sync_card_catalogs.py`, que baixa tudo de cada API (só os endereços das imagens, nunca as imagens) e
grava em `card` por upsert. Sem catálogo completo de um jogo a busca dele continua indo à API, com o cache por
termo, como antes. Cada jogo é independente: lock próprio (`pg_try_advisory_lock`, dois jogos podem carregar
juntos, o mesmo jogo não), commit por lote de mil cartas, registro em `card_catalog` só no fim de um idioma
completo, piso próprio, e a falha de um jogo não impede os outros.

| Jogo | Fonte | Idiomas do catálogo | Cartas (07/11/2026) | Piso |
|---|---|---|---|---|
| Pokémon | TCGdex, GraphQL em páginas (`en`) e lista REST (`pt`) | `en`, `pt` | 21.256 e 13.907 | 10.000 e 5.000 |
| Magic | Scryfall `bulk-data` → `oracle_cards` (JSON Lines gzip, ~25 MB, uma carta por nome) | `en` | 35.062 | 17.000 |
| Yu-Gi-Oh! | YGOPRODeck `cardinfo.php` e `cardinfo.php?language=pt` (~21 MB e ~18 MB) | `en`, `pt` | 14.656 e 10.887 | 7.000 e 5.000 |
| Lorcana | Lorcast `/v0/sets` e `/v0/sets/{código}/cards` | `en` | 3.519 | 1.700 |
| One Piece | optcgapi `allSetCards/`, `allSTCards/` e `allPromos/` | `en` | 5.009 impressões | 2.500 |
| Riftbound | Riftcodex `/cards?size=100&page=n` | `en` | 1.451 | 700 |
| Digimon | digimoncard.io `search?series=Digimon Card Game` (sem nome) | `en` | 4.586 | 2.300 |

Os pisos são cerca de metade da contagem real; vale também `max(piso, metade da carga anterior)` por jogo e
idioma (constante `CATALOG_MIN_SIZE`). O ritmo e o User-Agent são os de cada cliente (`Pace`). Os arquivos
grandes (Scryfall, YGOPRODeck) são lidos em fluxo, em lotes, nunca inteiros na memória. Página vazia encerra
a paginação e passar do teto de páginas (50) é erro; uma lista que sumiu (404) ou que não é uma lista é erro
e não um catálogo menor.

### Rodar à mão

Da raiz do repositório, com o ambiente da API (venv ativa) e as variáveis do `.env` carregadas
(`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`):

```bash
set -a; . ./.env; set +a
python src/jobs/sync_card_catalogs.py                       # cada jogo só sincroniza se a última carga completa de algum idioma dele tem 15 dias ou mais, ou não existe
python src/jobs/sync_card_catalogs.py --force               # ignora os 15 dias e baixa tudo de novo, os sete jogos
python src/jobs/sync_card_catalogs.py --game magic          # só o Magic (repita --game para mais de um)
python src/jobs/sync_card_catalogs.py --game magic --game yugioh --force
```

Os jogos são `pokemon`, `magic`, `yugioh`, `lorcana`, `one_piece`, `riftbound` e `digimon`. No Windows
(PowerShell), carregue o `.env` do seu jeito e rode
`.venv\Scripts\python.exe src\jobs\sync_card_catalogs.py --force`.

O job antigo `sync_pokemon_catalog.py` virou este (BP-74); quem o chamava à mão troca o nome.

- Cada carta leva também a marca de regulamento (`card.regulation_mark`), que vem na mesma consulta GraphQL;
  em 29/10/2026 ficaram sem marca 12.963 das 21.256 cartas em `en`. A recarga nunca troca uma marca boa por nula.
- Uma carga completa faz 7 requisições ao TCGdex (as edições do Pocket, as datas das edições, 3 páginas de
  GraphQL em `en` mais a página vazia que encerra, e 1 lista REST em `pt`) e leva cerca de 30 segundos, quase todos gravando no
  banco. Deixa uns 35 mil cartas em `card` (21.256 em `en` e 13.907 em `pt` em 29/10/2026).
- Entram **todas** as cartas, inclusive as que o TCGdex não tem imagem (1.590 em `en` e 652 em `pt`): ficam com
  `image_url = ""`, e o front mostra o quadro com o nome da carta. No `pt`, a imagem do `en` vale quando
  existe. O download de imagens em segundo plano e o envio da decklist tratam o endereço vazio sem erro.
  As cartas do Pokémon TCG Pocket (um jogo de celular) ficam de fora, pela imagem ou, quando não têm
  imagem, pela edição (série `tcgp` do TCGdex). Só o catálogo guarda carta sem imagem: a busca pela API,
  que vale enquanto não há catálogo, e a dos outros jogos continuam descartando.
- O código de saída é `0` quando todos os jogos sincronizaram, estavam recentes ou tinham outra execução
  rodando (o jogo sai sem fazer nada), e `1` se algum jogo falhou; esse jogo tenta de novo no dia seguinte e
  os outros não são afetados.
- Uma execução por vez **por jogo**: o job pega um `pg_try_advisory_lock` do jogo; se não conseguir, registra
  no log e passa ao próximo.
- Um idioma que volta com menos que o piso do jogo (a tabela acima) ou com menos da metade das cartas da
  carga anterior não é registrado: o jogo sai com falha, o catálogo antigo segue valendo e o dia seguinte
  tenta de novo. O piso vale também na primeira carga, que não tem anterior para comparar.
- Cada carta leva em `card.released_on` a data da coleção dela (`sets { id releaseDate }` do TCGdex, cruzado
  pelo id da coleção; as 220 coleções vêm numa requisição, e se ela falhar o job falha sem registrar nada).
  O import usa essa data para escolher entre as impressões de um mesmo nome (veja abaixo). Em 29/10/2026 as
  35.163 cartas têm data.
- A recarga nunca troca uma imagem boa por vazia nem uma data boa por nula (`COALESCE` no UPSERT de `card`). A paginação do `en` só
  termina na página vazia (no máximo 50 páginas).
- Se falhar no meio, o que já foi gravado fica, mas o idioma que não terminou não é registrado em
  `card_catalog`. Enquanto algum idioma faltar, a busca de Pokémon volta a usar a API, e a próxima execução
  refaz tudo (é upsert, então rodar de novo não duplica nada).
- Para ver quando foi a última carga:
  `SELECT * FROM card_catalog;` (o `synced_at` e quantas cartas cada idioma tem).

### Qual impressão o import escolhe

"1 Pikachu" tem mais de cem impressões. Entre as cartas de nome exato, o import fica com a de **marca de
regulamento mais nova** (A a Z; a carta sem marca fica por último), que é a que vale no Standard em vigor,
**mesmo sem imagem** (a tela mostra o nome); com a mesma marca, a **que tem imagem**; depois a de **coleção
mais recente** (coleção sem data por último, e entre datas vale o dia, não só o ano); em último caso, a primeira
da busca. A marca é uma letra A-Z: o TCGdex manda "None" para carta sem marca, e qualquer valor que não seja
exatamente uma letra (inclusive "ABCDEFG" ou "ß") vira NULL, no job e na escolha, sem nunca derrubar a carta.
Não há lista fixa de marcas legais. A busca em si não muda. Quando a busca vem cheia (60 cartas) e o catálogo
do jogo está completo, o import relê do banco todas as impressões do nome, porque a busca ordena por id e as
impressões novas de um nome com mais de 60 ficam depois do corte (sem catálogo, não há releitura). Limite
conhecido: a impressão que o jogador queria (uma reimpressão legal no formato do torneio, por exemplo) não é
pesada, só a marca mais nova. Em 29/10/2026 o import escolhe `me02.5-055` (J) para "Pikachu", `sv08.5-074`
(H) para "Eevee", `me02.5-020` (J) para "Charmander", `sv03.5-129` (G) para "Magikarp", `mep-037` (J, sem
imagem) para "Bulbasaur", `me03-050` (J) para "Gengar", `me03-063` (J) para "Snorlax", `sv04.5-174` (G) para
"Lucario" e `mep-039` (J, sem imagem) para "Squirtle". "Magikarp" e "Lucario" ficam em G, a marca mais nova que o
catálogo tem para o nome, que não é legal no Standard em vigor: a lista com eles é recusada no Standard e
aceita no Expandido.

Uma decklist guardada com uma carta sem imagem (`imageUrl` vazio) mostra, ao ser **lida** (rascunho, enviada ou
salva), a imagem que o catálogo tem hoje para a carta, se tiver; só a resposta muda, o banco continua com o
endereço vazio.

### "Mostrar mais" na busca

`GET /cards/search` aceita `offset` (inteiro, de 0 a 600, padrão 0; fora disso é 422) e devolve a mesma lista de
até 60 cartas de sempre, a partir da `offset`-ésima. A página é uma fatia da mesma resposta (mesma regra de
casamento, mesma ordem, português primeiro): com o catálogo de Pokémon cada idioma é lido até `offset + 60` e o
corte vem depois da junção ("pikachu" tem 227 cartas, em páginas de 60, 60, 60 e 47, sem nenhuma chamada ao
TCGdex). Nos outros jogos a primeira página vai à API como sempre e as seguintes saem do banco, do que o termo
guardou, sem chamar a API: onde a API cortou a resposta (o Scryfall pagina de 175 em 175, a lista `pt` do TCGdex
para em 60) o "mostrar mais" só mostra o que veio. A ordem de uma página 0 que veio direto da API pode diferir um
pouco da do banco, que também guarda as cartas de outras buscas.

### A busca local responde mais que a API (de propósito)

Com o catálogo completo, `GET /cards/search?game=pokemon` não chama o TCGdex e em três casos devolve **mais** que
a busca pela API devolvia. É melhoria decidida, e cada caso está fixado por um e2e
(`tests/e2e/test_card_no_picture_e2e.py`) para ninguém "consertar" de volta:

1. **Português acima de 60.** A API lia só as 60 primeiras cartas da lista em `pt` e completava com o inglês;
   o catálogo ordena todas as cartas em `pt`. Com 70 cartas que casam, a melhor da ordenação (que a API
   deixava em inglês) vem com o nome em português.
2. **A linha em português de uma carta que casa só pelo nome em inglês.** "dark" acha o Sino Sombrio
   (*Dark Bell*): a API procurava "dark" nos nomes em português, não achava, e devolvia a linha em inglês; o
   catálogo devolve a linha em português, que guarda o nome em inglês ao lado.
3. **Termo sem acento.** O TCGdex trata "pokémon" e "pokemon" como nomes diferentes (a API devolvia 0 para
   "pokemon" e para "flabebe"); o catálogo compara sem acento e sem diferenciar maiúsculas, como já fazia com
   as buscas guardadas. "flabebe" acha 11 cartas e "pokemon" acha 60.

O resultado nunca traz menos que o da API para os mesmos termos, só mais; a ordem e os campos seguem a mesma
regra (quem começa com o termo primeiro, depois o nome em inglês, cortado em 60).

### Os outros seis jogos (BP-74)

Além do Pokémon (acima), a busca e o import de Magic, Yu-Gi-Oh!, Lorcana, One Piece, Riftbound e Digimon passam a
responder do banco com o catálogo completo, sem chamar a API, com a mesma regra de casamento, de ordem, de
junção de idiomas e de corte em 60 (e o `offset` do "Mostrar mais"). Antes da primeira carga, ou enquanto
algum idioma do catálogo do jogo faltar, a busca vai à API como sempre. Um catálogo com mais de 30 dias
continua valendo, com aviso no log. O resultado local é **igual ou mais largo** que o da API para os mesmos
termos (conferido no catálogo real em 07/11/2026, tabela no fim desta seção); onde difere:

1. **Magic: uma carta por nome.** O catálogo é o arquivo `oracle_cards` (uma linha por nome, em inglês); não
   são todas as impressões. O `api_id` da carta é o da impressão que o Scryfall escolhe para ela, que pode ser
   outra que a busca pela API devolvia (a busca a une pelo nome em inglês, então o resultado é o mesmo).
   Ficam **fora** os layouts que a busca do Scryfall esconde por padrão e que não entram num deck (`art_series`,
   `token`, `double_faced_token`, `emblem`, `planar`, `scheme`, `vanguard`, `front_card`: 4.225 das 39.287 do
   arquivo).
2. **Magic em português continua pela API.** O arquivo só tem inglês, então o `pt` do Magic segue o caminho
   de antes (API + cache por termo de 30 dias + reaproveitamento do termo curto) e é unido ao `en` local, `pt`
   primeiro. "Completo nos idiomas do catálogo daquele jogo" é a regra: o idioma de fora vai à API.
3. **Carta sem imagem entra**, com `image_url = ""` (a regra do Pokémon desde a BP-61, Emenda 2A): o catálogo
   guarda a carta, a tela mostra o quadro com o nome. A busca pela API as descartava (Lorcana, One Piece:
   `card_image` nulo). Só o catálogo faz isso; o `to_cards` das buscas pela API não mudou.
4. **Riftbound deixa de ser aproximado.** O Riftcodex achava por aproximação (`fuzzy`) e devolvia 10 cartas no
   máximo; o catálogo acha pelo nome que contém o termo (sem acento e sem diferenciar maiúsculas) e devolve
   todas, cortadas em 60, com "Mostrar mais". O que a API achava só por aproximação, sem o termo no nome, já
   era descartado pela regra de casamento do serviço, que vale para as duas fontes. Fixado por e2e
   (`tests/e2e/test_card_catalogs_all_games_e2e.py`).
5. **Yu-Gi-Oh! acima de 60.** A API devolvia 60 por busca (`num=60`); o catálogo devolve todas as que casam,
   em páginas de 60.
6. **One Piece** carrega as três listas inteiras (`allSetCards/`, `allSTCards/`, `allPromos/`, 5.451 linhas,
   5.009 impressões: a de mais de uma lista vale uma vez, a última lista ganhando, como na busca). O import por
   código (`OP01-001`) acha a impressão pelo `api_id` no catálogo, sem chamar a API.
7. **Digimon.** O `getAllCards` do digimoncard.io só devolve `name` e `cardnumber` (medido em 07/11/2026: 4.586
   cartas, dois campos), sem tipo nem coleção. O catálogo usa a própria busca sem nome
   (`search?series=Digimon Card Game`), que devolve as mesmas 4.586 cartas com todos os campos, numa
   requisição de 4,6 MB, e passa pelo mesmo `_translate` da busca.

Conferência no catálogo real contra a API de verdade (07/11/2026, 32 termos): o catálogo teve **todas** as
cartas que a API devolveu (nenhuma a menos) e as que a API não devolvia:

| Jogo | Termos | API devolveu | Catálogo tem | Só no catálogo |
|---|---|---|---|---|
| Magic | bolt, goblin, angel, jace, ravnica, dragon, lightning bolt | 41, 173, 175, 33, 3, 174, 2 | 43, 267, 216, 33, 3, 303, 2 | a API corta na 1ª página de 175; e impressões "funny"/alquimia que o Scryfall esconde |
| Yu-Gi-Oh! | dark magician, blue-eyes, dragon, exodia, mago negro | 15, 21, 59, 8, 0 | 15, 21, 929, 8, 7 | o corte em 60 da API; "mago negro" acha pelo nome em português |
| Lorcana | mickey, elsa, stitch, maleficent, mouse | 33, 15, 17, 17, 67 | 64, 32, 35, 26, 108 | cartas sem imagem (a busca as descartava) |
| One Piece | luffy, zoro, nami, shanks, ace | 241, 91, 84, 54, 91 | 252, 93, 86, 58, 94 | impressões sem imagem |
| Riftbound | jinx, vi, ahri, fury, lee sin, yasuo | 10, 10, 10, 5, 10, 10 | 13, 63, 14, 6, 10, 11 | o corte em 10 da API aproximada |
| Digimon | agumon, gabumon, omni, angemon, greymon | 75, 23, 25, 33, 150 | os mesmos | nada |

Busca local medida no catálogo inteiro (mediana de 9 buscas, banco em Docker na mesma máquina): Lorcana, One
Piece, Riftbound e Digimon respondem em 8 a 36 ms; Pokémon ("pik" 253 ms, "pikachu" 246 ms), Magic ("bol" 259
ms, "lightning bolt" 232 ms) e Yu-Gi-Oh! ("dra" 207 ms, "dark magician" 158 ms) ficam em torno de 200 ms, porque a consulta varre as linhas
do jogo aplicando `translate/lower` (o `EXPLAIN` do Magic: 187 ms, `Bitmap Heap Scan` em `idx_card_game_name` e filtro
em 35 mil linhas). O índice de trigramas da seção seguinte resolve (Emenda 1).

O import usa a mesma busca. `CardPrintingsService`, a validação de formato da BP-58 e a preferência de
impressão do Pokémon não mudam.

### Índice de trigramas na busca (`pg_trgm`)

A busca local casa o nome sem acento e sem caixa (`lower(translate(name, ...)) LIKE '%termo%'`, e o mesmo para
`name_en`) e, sem índice, lia todas as linhas do jogo (de 150 a 330 ms no Pokémon, no Magic e no Yu-Gi-Oh!). Os
changeSets `067` e `068` (`037-card-trigram-search.xml`) criam a extensão `pg_trgm` e dois índices GIN
(`idx_card_name_trgm` e `idx_card_name_en_trgm`) **sobre a mesma expressão da consulta**
(`LIST_CARDS_BY_NAME`); a consulta não mudou, então o casamento, a ordem e os campos são os mesmos (um e2e compara
a resposta com e sem índice).

- **Produção não cai se o usuário não puder criar a extensão.** O `067` cria a extensão dentro de um bloco
  `DO ... EXCEPTION WHEN OTHERS`: se faltar permissão ou a extensão não existir no servidor, ele só avisa no log
  e o changeSet passa. O `068` tem a precondição "a extensão existe" com `onFail="CONTINUE"`: sem ela os
  índices são pulados **sem marcar o changeSet como rodado**, a busca segue funcionando como antes (sem índice) e
  o deploy seguinte tenta de novo. Para ligar depois, quem tiver permissão roda `CREATE EXTENSION pg_trgm;` no
  banco (no RDS, o `rds_superuser`; a extensão é "trusted" no PostgreSQL 13+) e faz o deploy. O Liquibase roda na
  EC2 com o `DB_USER` do `.env` da API (passo MIGRATION do workflow); não dá para provar daqui que ele pode criar
  a extensão, por isso a precondição.
- O índice é criado sem `CONCURRENTLY` (segura só escritas em `card` por alguns segundos; a API fica parada
  durante as migrations, como o passo já faz).
- Termo de 1 ou 2 letras não tem trigrama: o planner cai de propósito na leitura das linhas do jogo (como antes),
  e a busca mínima do deck builder já é de 3 letras (`MIN_TERM_LENGTH`).
- Rollback: `rollbackCount 2` apaga os índices e a extensão.
- Medidas (mesmo banco, em 07/11/2026): mediana de 9 buscas completas (as duas línguas do jogo, com o banco em Docker na mesma máquina, enquanto a banca da BP-73 rodava; uma ida e volta ao banco custava 15 ms nessa hora, e a busca faz 3 ou 4) e o tempo do SQL de uma língua pelo `EXPLAIN ANALYZE`. **Sem índice → com índice**, termo de 3 letras: Pokémon "pik" 201 → 14,5 ms (SQL 66 → 3,3 ms); Magic "bol" 317 → 16,8 ms (SQL 166 → 4,1 ms); Yu-Gi-Oh! "dra" 421 → 68 ms (SQL 168 → 26 ms; "dra" casa 1.200 cartas e o que sobra é conferir e ordenar essas linhas). Termo longo: "pikachu" 222 → 15 ms, "lightning bolt" 275 → 18 ms, "dark magician" 293 → 21 ms. Termo de 1 ou 2 letras ("pi", "bo", "dr") não tem trigrama: o planner usa só o índice do jogo e lê as linhas, 123 a 263 ms, como antes. O índice custa 3,7 MB (`name`) e 0,8 MB (`name_en`) nas 35 mil cartas do Magic e do Pokémon (5,2 e 1,6 MB com Pokémon, Magic e Yu-Gi-Oh! juntos, 96 mil linhas) e leva 1,3 s para ser criado; inserir as 35 mil cartas fica no ruído (Magic 163 s com índice contra 150 s sem, Pokémon 120 s contra 119 s, medianas de 3 rodadas alternadas, na máquina carregada pela banca).

### Em produção

O deploy (`.github/workflows/workflow.yml`, passo "Instalar o cron dos catálogos de cartas") instala no
crontab do usuário `ubuntu` uma linha que roda o job **todo dia às 04:17** do relógio do servidor, com a venv
e o `.env` da API, gravando em `/home/ubuntu/projeto/battlezone-api/logs/catalog.log`. Como o job só trabalha
num jogo quando a última carga de algum idioma dele tem 15 dias ou mais, na maioria das madrugadas ele só
registra "up to date" e sai. A primeira carga acontece na madrugada seguinte ao deploy, e uma falha é refeita
no dia seguinte. A linha leva o comentário `# battlezone-pokemon-catalog` (a marca do tempo em que o job era
só do Pokémon, mantida de propósito): é por ele que o deploy troca a linha antiga, que chamava
`sync_pokemon_catalog.py`, pela nova, sem duplicar e sem tocar nas outras.

Para rodar na hora no servidor: `cd /home/ubuntu/projeto/battlezone-api && set -a && . ./.env && set +a &&
venv/bin/python src/jobs/sync_card_catalogs.py --force` (ou `--game magic`, para um jogo só).

## Fila de espera (job)

Quando abre uma vaga (cancelamento do jogador, remoção pelo organizador ou recusa), ela é oferecida na hora
**só ao primeiro da fila** (ordem de `registered_at`), que a tem reservada por 30 minutos (status `held`):
`POST /tournaments/{id}/registrations/me/accept` (torneio gratuito) ou o checkout (torneio pago) a confirmam, e
`.../me/decline` a passa ao próximo. Quem recusa ou deixa vencer sai da fila (inscrição `cancelled`).

O prazo vencido é tratado pelo job `src/jobs/advance_waitlists.py`, que percorre os torneios abertos com alguém
`waitlisted` ou `held`, ou com um checkout vencido por resolver: cancela as ofertas vencidas (avisa "você perdeu a
vez"), cancela de vez o `awaiting_payment` vencido sem pagamento vivo (sem aviso) e oferece as vagas livres ao
próximo. Uma execução por vez (`pg_try_advisory_lock`); outra que chegar sai sem fazer nada. Só escreve no log
quando ofereceu, venceu ou largou alguma coisa; sai com 1 se um torneio falhou.

Regras da fila (Código de Defesa do Consumidor, informação clara e prévia):

- **Aceite:** o `POST /tournaments/{id}/registrations` que cai na fila exige `acceptWaitlistRules: true`
  (senão 409 "Para entrar na fila de espera, leia e aceite as regras da fila."); o horário do aceite fica
  em `registration.waitlist_rules_accepted_at`. Quem pega vaga direto não precisa.
- **Sem ofertas das 22h às 8h** (horário de Brasília): a vaga que abre à noite é oferecida na primeira passada
  a partir das 8h, e o prazo de uma oferta só conta o tempo fora da noite (`offer_deadline`: uma oferta às
  21:50 vence às 08:20). O prazo de pagamento da inscrição direta não muda.
- **Vale a hora do pagamento:** antes de deixar vencer um `held` ou `awaiting_payment` com checkout aberto, o
  job consulta o Mercado Pago pela `external_reference` (`/v1/payments/search`); fora dele, só o clique do próprio jogador em "Pagar" (antes do lock do torneio) faz essa consulta: cadastro, cancelamento, recusa e remoção pelo organizador nunca a fazem. Pagamento criado até o prazo e
  `approved`, `pending`, `in_process` ou `authorized` segura a vaga (não conta como livre, ninguém recebe oferta
  por ela); recusado, cancelado ou estornado deixa vencer. O webhook aprovado com `date_created <= held_until`
  confirma mesmo chegando depois; criado depois do prazo é reembolsado. Se o Mercado Pago não responde, nada
  vence e a próxima passada tenta de novo (depois de 24 h sem resposta o log registra erro, sem vencer).
- **Vaga segurada:** enquanto o job não decide, a inscrição vencida com checkout aberto conta como vaga ocupada
  para quem se inscreve, cancela, recusa ou é removido: o novato vai para a fila e a vaga segue ao próximo na
  passada seguinte do job (até 1 minuto). Um pagamento nunca confirma além de `max_players`: se acontecer, é
  reembolsado e o log registra ERROR.
- **Pagamento no último segundo:** o Mercado Pago demora um pouco para mostrar na busca um pagamento recém-criado.
  Por isso o job só vence um `held` ou `awaiting_payment` **com checkout aberto** depois de `held_until` + 5 minutos
  (`PAYMENT_GRACE`); sem checkout vence no `held_until`. Nesses 5 minutos a vaga continua ocupada e a oferta
  seguinte não sai, e o clique do jogador em "Pagar" também não cancela: responde 409 `payment_under_review` (a fronteira
  é a do SQL do job: até `held_until` + 5 minutos, inclusive). Se mesmo assim o job cancelar (a inscrição fica `cancelled` e **guarda o `held_until`**, que
  a API não devolve), um webhook aprovado com `date_created <= held_until` revive e confirma a inscrição, sem
  reembolso, desde que ainda haja vaga (mesma contagem de `_pay`); sem vaga, reembolsa e registra ERROR. Recusa,
  cancelamento do jogador, remoção pelo organizador e cancelamento do torneio limpam o `held_until` e não revivem.
- **Uma referência por inscrição:** o segundo checkout reaproveita a `external_reference` do primeiro, então o
  PIX do primeiro clique continua valendo. A preferência leva o maior entre o prazo da inscrição e daqui a 30 minutos em
  `expiration_date_to`, `expires` e `date_of_expiration` (o Mercado Pago não aceita PIX mais curto): um PIX gerado
  dentro do prazo segura a vaga até ser pago ou vencer.

### Pagamento em andamento, aviso de estorno e conferência diária

- **Último estado do pagamento:** todo webhook de pagamento da inscrição grava na linha
  `last_payment_status` (`pending`, `in_process`, `approved`, `rejected`, `cancelled`, `refunded`,
  `charged_back` ou `expired`), o id, a hora de criação e, no PIX, a validade (`last_payment_*`). Um pagamento mais
  antigo não sobrescreve um mais novo. Nenhuma requisição consulta o Mercado Pago para isso.
- **`paymentInProgress`:** a resposta da inscrição (`/me` e a lista do jogador) ganha esse booleano; vale `true`
  enquanto o último estado é `pending` ou `in_process`, o PIX não venceu e a inscrição ainda espera o pagamento.
- **"Pagar" travado:** `POST .../me/checkout` com `paymentInProgress` devolve 409 com `reason: "payment_in_progress"`
  e não cria preferência nem consulta o Mercado Pago. PIX: "Você já gerou um PIX para esta inscrição. Pague pelo
  código que recebeu; ele vale até HH:MM." Cartão em análise: "Seu pagamento está em análise no Mercado Pago. Aguarde
  a confirmação; não é preciso pagar de novo." Recusado, cancelado, expirado (webhook) ou PIX vencido pelo relógio
  liberam o botão. O job da fila não grava esse estado: a validade do PIX já cobre o vencimento.
- **Aviso de estorno:** todo estorno que o back faz e o Mercado Pago aceita avisa o jogador no sino (tipo
  `payment_refunded`, "Seu pagamento foi devolvido") e por e-mail, com o motivo e "No PIX, o valor volta em
  instantes. No cartão, aparece conforme a sua fatura." O motivo fica em `registration.refund_reason`:
  `late_payment`, `tournament_full`, `duplicate_payment`, `tournament_cancelled`, `seat_taken` (a vaga já tinha ido
  ao próximo) e, além dos cinco do contrato, `wrong_amount` e `registration_closed`. Estorno que falhou não avisa
  como devolvido (a inscrição fica `refund_status = failed`).
- **Conferência diária** (`src/jobs/reconcile_payments.py`, 06:00 de Brasília, job `RECONCILE` do `workflow.yml`
  por `schedule`): só confere, não estorna nem altera nada. Procura, nas inscrições pagas, (a) pagamento aprovado em
  inscrição cancelada, sem estorno e sem pagamento aplicado (últimos 7 dias, até 200); (b) estorno marcado `failed`
  (últimos 60 dias, até 100); (c) inscrição confirmada sem pagamento aprovado ou cujo pagamento está `refunded`,
  `charged_back` ou `cancelled` no Mercado Pago (últimos 60 dias e só as feitas desde `CHECKOUT_LIVE_SINCE`, 28/10/2026
  20:15 -03:00, o merge da BP-55: provisório, está no serviço; até 300). As mais novas vêm primeiro e cada lista tem o
  próprio limite. Cada achado é uma linha ERROR (inscrição,
  torneio, pagamento e tipo, sem token); loja sem token ou Mercado Pago fora do ar também é achado
  (`could_not_check`). Com achado, ou com um limite atingido (ERROR "cobertura parcial, N inscrições não conferidas"), sai com
  código 1 e a execução do GitHub Actions fica vermelha; sem achado sai com 0 e escreve um resumo. Rodar à mão: `python src/jobs/reconcile_payments.py`.

### Conexões com o banco

**Toda** requisição usa **uma** conexão do Postgres: `src/main.py` liga a dependência `request_connection`
(`utils/sql_db_utils.py`) no app inteiro, e ela abre um escopo em que todo `DbUtils.connect()` devolve a mesma
conexão, aberta na primeira vez que alguém a pede e fechada depois da resposta e das tarefas em segundo plano,
mesmo com erro (o que ficou sem `commit` é descartado). A dependência precisa ser `async`: uma síncrona roda
numa thread com cópia do contexto, e o escopo morreria com a cópia. O escopo é reentrante: um
`DbUtils.shared()` dentro de uma requisição (o webhook de pagamento) usa a conexão dela e não a fecha. O job faz
o mesmo com `DbUtils.shared()`; fora de um escopo (scripts, testes) cada chamada abre a sua, como antes.
Como os repositórios de uma requisição dividem a conexão, o `commit` de um encerra a transação de todos:
os serviços de fora da fila só leem entre o lock e a escrita, e os da inscrição fazem a contagem, a reativação
e a gravação dentro do lock do torneio, sem chamar o Mercado Pago.

### Rodar à mão

```bash
set -a; . ./.env; set +a
python src/jobs/advance_waitlists.py
```

### Em produção

O passo "Instalar o cron das filas de espera" do deploy instala no crontab do `ubuntu` uma linha **a cada
minuto**, com a venv e o `.env` da API, gravando em `/home/ubuntu/projeto/battlezone-api/logs/waitlists.log`.
A linha leva o comentário `# battlezone-advance-waitlists`; é por ele que o deploy a troca sem duplicar e sem
tocar nas outras (inclusive a do catálogo). Uma oferta vence, no máximo, um minuto depois dos 30 minutos.

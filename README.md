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
| Pokémon | TCGdex, GraphQL em páginas (`en`) e lista REST (`pt`) | `en`, `pt` | 21.432 e 14.189 | 10.000 e 7.000 |
| Magic | Scryfall `bulk-data` → `oracle_cards` (JSON Lines gzip, ~25 MB, uma carta por nome) | `en` | 35.062 | 17.000 |
| Yu-Gi-Oh! | YGOPRODeck `cardinfo.php` e `cardinfo.php?language=pt` (~21 MB e ~18 MB) | `en`, `pt` | 14.656 e 10.886 | 7.000 e 5.000 |
| Lorcana | Lorcast `/v0/sets` e `/v0/sets/{código}/cards` (uma impressão por nome, veja abaixo) | `en` | 2.720 nomes (3.519 impressões) | 1.400 |
| One Piece | optcgapi `allSetCards/`, `allSTCards/` e `allPromos/` | `en` | 5.009 impressões | 2.500 |
| Riftbound | Riftcodex `/cards?size=100&page=n` | `en` | 1.451 | 700 |
| Digimon | digimoncard.io `search?series=Digimon Card Game` (sem nome) | `en` | 4.586 | 2.300 |

Os pisos são cerca de metade da contagem real; vale também `max(piso, metade da carga anterior)` por jogo e
idioma (constante `CATALOG_MIN_SIZE`), e as cartas são contadas por `api_id` diferente (uma fonte que repete
uma carta não chega ao piso com cópias). O teto é **absoluto**, 4 vezes o piso (Magic: 68.000 contra 35.062; todo
jogo está entre 48% e 60% do teto; o Pokémon `en` é o mais perto, com as 2.480 cartas de Pocket e nenhuma
inválida contadas: 23.912 de 40.000): uma fonte sem fim para no teto, o jogo falha e nada é registrado. As cartas
que o cliente descartou (campo faltando, endereço que não é `https`, campo que o banco não guarda, os layouts
extras do Magic, as linhas em branco do arquivo do Scryfall, as cartas de Pocket e as inválidas de uma página do
TCGdex) e as impressões do Lorcana sem imagem que esperam na memória contam para o teto, então uma
fonte só de cartas ruins também para; passou de 75% do teto, contados os itens (as cartas guardadas e as
descartadas, como no teto), o log avisa ("close to the ceiling") e é hora de subir o piso e o teto juntos. **Uma carga recusada pelo teto apaga o que ela mesma criou**: as linhas do idioma
com `id` maior que o maior `id` de antes da carga e carimbo da própria carga (as que ela só atualizou ficam, e
um `api_id` de decklist nunca sai), no máximo o teto. Ela **não desfaz** as linhas já existentes que atualizou
(nomes e `fetched_at` novos, até a próxima carga boa); erro de rede, prazo e idioma abaixo do piso também não
apagam nada, porque as cartas gravadas são válidas. Cada jogo tem um prazo de **45 minutos mais a maior chamada ao
banco em curso**: toda chamada do job ao banco é limitada a **120 s** (`statement_timeout` da sessão, posto
logo depois de pegar o lock do jogo; o do PostgreSQL conta também a espera por lock), então o prazo de um jogo é
de 45 min mais 120 s. A carga mais lenta medida levou 375 s; estourado, o jogo falha, o log diz "stopped by the
deadline" e o lock é solto. O prazo usa `SIGALRM`, que só existe no Linux (onde o cron roda): no Windows ele não
vale. O erro chega como `TimeoutError`, ou como o erro de leitura do `requests` quando o alarme cai dentro do
download.

O ritmo e o User-Agent são os de cada cliente (`Pace`). Os arquivos grandes (Scryfall, YGOPRODeck) são lidos
em fluxo, em lotes de mil cartas **ou 8 MiB de texto cru, o que vier primeiro** (o lote é cortado, nunca
recusado: um JSON ocupa até 24 vezes o seu texto na memória, e o lote real do Magic tem 5,3 MB (o maior, 5,2 MiB: até os 8 MiB a folga é de 1,5 vez) e o do
Yu-Gi-Oh! 1,5 MB), nunca inteiros na memória. Cada item do Yu-Gi-Oh! e cada linha do Magic tem no máximo 1 MiB,
e mais de 1 MiB de espaços e vírgulas sem item também é erro, e o trecho do Yu-Gi-Oh! entre o `"data"` e o `[` entra
nessa conta. O Yu-Gi-Oh! pesa em caracteres, o Magic em bytes. Uma resposta que é lida inteira (Pokémon, Lorcana,
One Piece, Riftbound, Digimon e a entrada do `bulk-data` do Scryfall) tem **teto de 20 MiB**, pelo
`Content-Length` (um cabeçalho que não é número é ignorado) e, sempre, contando os bytes já decodificados (um
gzip pequeno que incha não passa); passou disso, o jogo falha com `ValueError`. **O Yu-Gi-Oh! é a exceção ao
teto por resposta**: a lista `en` real tem 20,45 MiB (97% dos 20 MiB), é lida em fluxo e limitada por lote e por
item, e o `capped` ali recusaria a carga real. À parte, a maior resposta lida inteira é a do Digimon, 4,4 MB; 20 MiB de
JSON custam uns 84 MiB para ler. Uma linha do arquivo do Scryfall com mais de 1 MiB
é erro (um `.gz` de poucos KB pode esconder centenas de MB sem uma quebra de linha), e o endereço do arquivo
tem de ser `https` em `scryfall.io` (um redirecionamento não é seguido). Página vazia encerra a paginação; o
Riftbound passa do teto de 50 páginas de 100 (5.000 cartas, hoje são 1.451) com erro previsto, e uma lista que
sumiu (404) ou que não é uma lista também é erro, e não um catálogo menor. Uma carta que o banco não guarda
(um NUL ou um surrogate solto num campo, ou um `api_id` ou nome com mais de 500 caracteres, que estoura o
btree; ou um `type` ou `set_name` com mais de 500, ou um endereço de imagem com mais de 2.000) é descartada, e o
jogo segue. A carta cujo `apiId`, nome ou nome em inglês (no Magic, o `oracleName`) tem um caractere de controle (um
tab, uma quebra de linha, qualquer um de `\x00` a `\x1f`) também não entra, porque o PUT do deck recusa esses
caracteres e a busca não pode devolver uma carta que o deck não guarda: a Marreta Mágica (`85852291`, cujo nome em
português traz uma quebra de linha) sai do catálogo `pt` e a `en` fica. No `type`, na edição e no nome em inglês fora
do Magic o tab e a quebra de linha seguem sendo texto. O log traz uma linha por lote ("Skipped N cards, the first ...") e não uma por carta.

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
  banco. Deixa uns 35 mil cartas em `card` (21.432 em `en` e 14.189 em `pt` em 07/11/2026).
  Uma página com mais cartas que o `size` pedido (10.000) é uma fonte que o ignorou: a carga falha com `ValueError`
  antes de ler uma carta dela, e nada é registrado.
- Entram **todas** as cartas, inclusive as que o TCGdex não tem imagem (1.590 em `en` e 652 em `pt`): ficam com
  `image_url = ""`, e o front mostra o quadro com o nome da carta. No `pt`, a imagem do `en` vale quando
  existe. O download de imagens em segundo plano e o envio da decklist tratam o endereço vazio sem erro.
  As cartas do Pokémon TCG Pocket (um jogo de celular) ficam de fora, pela imagem ou, quando não têm
  imagem, pela edição (série `tcgp` do TCGdex). Só o catálogo guarda carta sem imagem: a busca pela API,
  que vale enquanto não há catálogo, e a dos outros jogos continuam descartando.
- Da carta em inglês a carga guarda na memória, para completar o `pt`, só o que o `pt` lê (id, nome, imagem, tipo, marca,
  edição com id e nome, o dia da edição e se é de Pocket), cada texto cortado em 501 caracteres (a imagem em 2.001) e
  o que não é texto como `null`; o resto da carta é jogado fora, então poucas cartas de 1 MiB não enchem a memória.
- O código de saída é `0` quando todo jogo sincronizou ou estava em dia, e `1` quando algum falhou **ou estava
  preso por outra execução**; esse jogo tenta de novo no dia seguinte e os outros não são afetados.
- Uma execução por vez **por jogo**: o job pega um `pg_try_advisory_lock` do jogo; se não conseguir, avisa no
  log (`WARNING`: "another run holds the lock; if it is the cron of yesterday, it is stuck"), sai com `1` para
  aquele jogo e passa ao próximo. Um lock que continua pego dia após dia é uma execução presa.
- Um idioma que volta com menos que o piso do jogo (a tabela acima) ou com menos da metade das cartas da
  carga anterior não é registrado: o jogo sai com falha, o catálogo antigo segue valendo e o dia seguinte
  tenta de novo. O piso vale também na primeira carga, que não tem anterior para comparar.
- Cada carta leva em `card.released_on` a data da coleção dela (`sets { id releaseDate }` do TCGdex, cruzado
  pelo id da coleção; as 220 coleções vêm numa requisição, e se ela falhar o job falha sem registrar nada).
  O import usa essa data para escolher entre as impressões de um mesmo nome (veja abaixo). Em 29/10/2026 as
  35.163 cartas têm data.
- A recarga nunca troca uma imagem boa por vazia nem uma data boa por nula (`COALESCE` no UPSERT de `card`). A paginação do `en` só
  termina na página vazia (no máximo 50 páginas).
- Se falhar durante a carga, o que já foi gravado fica, mas o idioma que não terminou não é registrado em
  `card_catalog`. Enquanto algum idioma faltar, a busca de Pokémon volta a usar a API, e a próxima execução
  refaz o que falta (é upsert, então rodar de novo não duplica nada).
- Os 15 dias valem **por jogo e por idioma**: só o idioma que está devido (ausente ou com 15 dias ou mais) é
  baixado, e `--force` baixa todos. A exceção é o `pt` do Pokémon, que é montado do `en` (`CATALOG_NEEDS`): `pt`
  devido puxa o `en` junto. Se o `pt` do Yu-Gi-Oh! falha no piso, no dia seguinte os 21 MB do `en` não são
  baixados de novo.
- **O catálogo apaga o que sumiu da fonte.** Ao fim de um idioma completo, depois do piso e antes do registro,
  o job apaga as linhas desse jogo e idioma que nenhuma carga carimbou nos últimos 30 dias (`fetched_at`: cada
  carga carimba todas as que vieram, então uma carta tem de faltar em duas cargas seguidas) **e** cujo `api_id`
  não está em nenhuma decklist nem em nenhuma lista salva (um `api_id` de decklist nunca é apagado; por isso a
  busca pode mostrar, no lugar da impressão que a carga escolheu, uma que uma decklist guardou). O `pt` do
  Magic, que vem de buscas e não do catálogo, nunca entra. **Uma carga apaga no máximo 10% do idioma** (do que
  ela mesma trouxe, as mais velhas primeiro): uma fonte que responde a metade de si duas vezes seguidas perde um
  décimo do catálogo e o resto espera a carga seguinte, em vez de o catálogo ser esvaziado (duas cargas parciais
  de 53% apagariam 47%; apagam 10%); uma remoção legítima maior escoa em duas ou três cargas. Quando apaga o
  máximo, o log avisa. Se o apagamento estourar os 120 s do `statement_timeout` (um lock na tabela `card`, por
  exemplo), o idioma não é registrado e o dia seguinte refaz; ele também desliga o laço aninhado
  (`enable_nestloop = off`, só na sua transação): com a estatística de uma tabela que acabou de crescer o
  planejador escolheu um laço aninhado para o `NOT EXISTS` que levou 57 s com 60.000 ids, e o hash leva 0,1 s. Os ids das decklists são lidos uma vez
  só (CTE `MATERIALIZED` e `NOT EXISTS`, que usa um hash; o `NOT IN` levava minutos com 400 mil ids):
  com 2.000 listas salvas de 200 cartas (400 mil ids de 96 caracteres, 361 mil diferentes) e 14.656 candidatas, o
  `NOT IN` passou de 60 s (cancelado) e o `NOT EXISTS` levou 1,3 s, com um `Seq Scan` em cada tabela de decklist;
  com 500 listas de 3 cartas os dois levam 37 ms, e com 1.500 o `NOT IN` leva 6,2 s e o `NOT EXISTS` 52 ms.
  Uma fonte que **troca todos os ids** de um idioma deixa a busca com a carta em dobro por 30 a 45 dias, até o
  apagamento limpar as antigas (onde a junção é pelo `api_id`; as que estão em decklist ficam). A main não
  apagava nada em `card`: lá as linhas dos ids velhos ficariam para sempre.
- Para ver quando foi a última carga:
  `SELECT * FROM card_catalog;` (o `synced_at` e quantas cartas cada idioma tem).

### Qual impressão o import escolhe

"1 Pikachu" tem mais de cem impressões. Entre as cartas de nome exato, o import fica com a de **marca de
regulamento mais nova** (A a Z; a carta sem marca fica por último), que é a que vale no Standard em vigor,
**mesmo sem imagem** (a tela mostra o nome); com a mesma marca, a **que tem imagem**; depois a de **coleção
mais recente** (coleção sem data por último, e entre datas vale o dia, não só o ano); em último caso, a primeira
da busca. A marca é uma letra A-Z: o TCGdex manda "None" para carta sem marca, e qualquer valor que não seja
exatamente uma letra (inclusive "ABCDEFG" ou "ß") vira NULL, no job e na escolha, sem nunca derrubar a carta.
Não há lista fixa de marcas legais. A busca em si não muda. Com o catálogo do jogo, o import nem roda a busca:
lê do banco todas as impressões do nome exato (`list_named`), na ordem "com imagem, depois menor `api_id`",
porque a busca ordena por id, corta em 60 e em alguns jogos mostra uma linha por nome. **No Magic o banco também
é lido antes da Scryfall**: o catálogo tem o `en`, mas não o `pt`, que vem da API; um nome em inglês que o
catálogo tem não vai à Scryfall (uma ida por nome, de 0,35 a 1,4 s), e só um nome que o banco não tem (em
português, novo ou errado) roda a busca, que guarda o `pt` da API, e o banco é lido de novo. **O que muda:** um
import frio de nome em inglês devolve a linha `en`, mesmo que a Scryfall tenha a impressão em português; depois
que alguém buscou o nome o banco tem a `pt`, que vem na frente, e o import devolve a `pt`. As duas são cartas
válidas do mesmo nome. Import de 60 nomes em inglês do catálogo: 3 idas ao banco por nome e 0 chamadas à
Scryfall: cerca de 0,3 s para 60 nomes com a ida ao banco a 1 ms, 4 a 6 s com a ida ao banco a 25 ms (a regra de
aceitação é `tempo(N nomes) <= 3 x N x (ida + 5 ms) + 0,5 s`). Na primeira vez, o nome em inglês devolve a linha
em inglês. **A mesma carta em duas linhas:** no Magic cada impressão tem `apiId` próprio, então a busca (que
mostra a `pt`) e o import (que pode devolver a `en`) trazem `oracleName`, o nome em inglês em minúsculas, que
junta as impressões da mesma carta no deck e no import (`3 Tavern Swindler` e `1 Vigarista da Taverna` são uma
linha de 4); nos outros jogos vai `null` e vale o `apiId`. A carta do Magic cujo nome em inglês, em minúsculas, passa de
200 caracteres (um `ß` vira `ss`) não entra no catálogo nem na busca: é o que o `oracleName` do deck aceita. **O que o
servidor faz e não faz com o `oracleName`:** (1) guarda o do deck como a tela mandou, como já guarda o `name` e o
`apiId`, e nada no servidor o lê; quem o altera só junta linhas do próprio deck. (2) No Magic, 16 nomes têm de 2 a 6
impressões em inglês diferentes (`Sly Spy`, `Everythingamajig`, `Pick Your Poison`, `Fast // Furious`...); o import e a
tela as juntam em uma linha, que é a regra do Magic (o limite é por nome em inglês). (3) A carta que sai da fonte no
mesmo instante em que um deck a cita pode ficar fora do cache; é o estado que a checagem de formato e a imagem já
tratam (uma carta que o cache não tem), e os decks salvos antes desta tarefa não são migrados (iguais à main). Sem
catálogo, só a busca roda. Limite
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
termos; onde difere:

1. **Magic e Lorcana: uma linha por nome.** A busca mostra cada nome uma vez, como a API fazia, e a linha que
   fica é a **com imagem e, depois, a de menor `api_id`** (a mesma em todas as páginas). O corte em 60 vem
   depois disso, na consulta (`DISTINCT ON`), então uma página de 60 são 60 nomes. No Magic a chave é o nome em
   inglês (a mesma de `same_card`), porque a tabela `card` também guarda as impressões que buscas e imports
   gravaram, além da carta do `oracle_cards`; no Lorcana a chave é o nome com a versão ("Elsa - Snow Queen"), e a carga já grava uma impressão
   por nome.
   O **Magic não tem desempate por impressão**: o `oracle_cards` já é uma carta por nome, escolhida pelo
   Scryfall, e as linhas a mais vêm de buscas e imports; a linha mostrada é a com imagem e a de menor `api_id`,
   que é o que a main fazia (`joined.setdefault`, a de menor id) mais o refinamento da imagem. O **import**
   escolhe entre todas as impressões do nome (`CardsRepository.list_named`, por nome exato), como sempre
   escolheu, e não entre as linhas que a busca mostra; no Magic, com a impressão com imagem na frente.
2. **Magic: uma carta por nome.** O catálogo é o arquivo `oracle_cards` (uma linha por nome, em inglês); não
   são todas as impressões. O `api_id` da carta é o da impressão que o Scryfall escolhe para ela, que pode ser
   outra que a busca pela API devolvia (a busca a une pelo nome em inglês, então o resultado é o mesmo).
   Ficam **fora** os layouts que a busca do Scryfall esconde por padrão e que não entram num deck (`art_series`,
   `token`, `double_faced_token`, `emblem`, `planar`, `scheme`, `vanguard` e `front_card`, que existe: 291
   cartas de memorabilia; 4.225 das 39.287 do arquivo em 07/11/2026).
3. **Magic em português continua pela API.** O arquivo só tem inglês, então o `pt` do Magic segue o caminho
   de antes (API + cache por termo de 30 dias + reaproveitamento do termo curto) e é unido ao `en` local, `pt`
   primeiro. "Completo nos idiomas do catálogo daquele jogo" é a regra: o idioma de fora vai à API. Se a API do
   `pt` está fora, a busca responde só o inglês local (sem aviso) e dá 502 apenas quando nada casa; cada termo
   novo com a API fora custa o tempo da tentativa (sem cache negativo, como já era).
4. **Carta sem imagem entra**, com `image_url = ""` (a regra do Pokémon desde a BP-61, Emenda 2A): o catálogo
   guarda a carta, a tela mostra o quadro com o nome. A busca pela API as descartava. Só o catálogo faz isso;
   o `to_cards` das buscas pela API não mudou. No One Piece uma promo **sem** imagem nunca substitui a carta de
   mesmo código que tem imagem em outra lista (`OP01-025`: 40 códigos estavam nesse caso); ficam sem imagem só os
   98 códigos que não têm imagem em nenhuma lista. Cartas sem imagem no catálogo (07/11/2026): Pokémon 2.554
   (1.763 em `en` e 791 em `pt`), One Piece 98, Lorcana 0 (depois da regra da impressão, abaixo), Magic, Yu-Gi-Oh!,
   Riftbound e Digimon 0. A tela mostra o quadro com o nome da carta.
5. **Riftbound deixa de ser aproximado.** O Riftcodex achava por aproximação (`fuzzy`) e devolvia 10 cartas no
   máximo; o catálogo acha pelo nome que contém o termo (sem acento e sem diferenciar maiúsculas) e devolve
   todas, cortadas em 60, com "Mostrar mais". O que a API achava só por aproximação, sem o termo no nome, já
   era descartado pela regra de casamento do serviço, que vale para as duas fontes. Fixado por e2e
   (`tests/e2e/test_card_catalogs_all_games_e2e.py`).
6. **Termos largos mostram mais cartas** ("dra" no Yu-Gi-Oh!, "bol" no Magic, "luffy" no One Piece): o catálogo
   é mais completo que a API, que cortava a resposta (60 no Yu-Gi-Oh!, 175 por página no Scryfall, 10 no
   Riftcodex) ou não tinha a carta; a regra de ordem é a mesma.
7. **One Piece** carrega as três listas inteiras (`allSetCards/`, `allSTCards/`, `allPromos/`, 5.451 linhas,
   5.009 impressões: a de mais de uma lista vale uma vez, a última lista ganhando, como na busca). O import por
   código (`OP01-001`) acha a impressão pelo `api_id` no catálogo, sem chamar a API. Cada lista é lida e solta antes
   de a seguinte ser pedida, e as impressões somadas têm teto de 10.000 (4 vezes o piso do jogo, o mesmo teto do serviço):
   passou disso depois de uma lista, o jogo falha com `ValueError`.
8. **Digimon.** O `getAllCards` do digimoncard.io só devolve `name` e `cardnumber` (medido em 07/11/2026: 4.586
   cartas, dois campos), sem tipo nem coleção. O catálogo usa a própria busca sem nome
   (`search?series=Digimon Card Game`), que devolve as mesmas 4.586 cartas com todos os campos, numa
   requisição de 4,6 MB, e passa pelo mesmo `_translate` da busca.
9. **Lorcana: uma impressão por nome, escolhida na carga.** O Lorcast manda as cartas por coleção, e uma carta
   do mesmo nome sai em várias. A carga grava **uma impressão por nome** (2.720 linhas contra as 3.519
   impressões), pela regra: a coleção **numerada** (`1`, `2`... `14`) antes das demais (promos `P1`, `cp`, `D23`,
   `Coconut`, `Q3`...), a que saiu **mais cedo**, e na coleção o **número de coleção menor** (a carta base, 88,
   antes da Enchanted, 210; os números que não são número, como `4a` e `25ja`, por último). O **nome** que
   conta é o sem caixa e sem aspas (`casefold` e sem `"`): `Down in New Orleans` e `Down In New Orleans` são
   uma carta (nove pares da carga real), e a linha guarda o nome como a impressão vencedora o grafa. A
   **Format Coconut** (24 cartas, em preto e branco) tem o nome com aspas, `Mickey Mouse - "Brave Little
   Tailor"`, e não entra: cada uma tem a impressão normal do mesmo nome (24 de 24); `Flotsam - Ursula's
   "Baby"`, que não tem, fica. Logo o import do nome com aspas não acha a carta, igual à main, que nunca teve a
   Coconut. Uma impressão sem imagem não toma o lugar de uma com imagem: espera e só entra, no último lote, se
   nenhuma impressão do nome tem imagem (66 nomes só existem em coleção que não é numerada, e nenhum nome ficou
   sem imagem em todas). A regra reproduz os três casos que a main escolhia: `Mickey Mouse - Brave Little
   Tailor` é The First Chapter nº 115, `Stitch - Alien Buccaneer` é Azurite Sea nº 72 e `Stitch - Carefree
   Snowboarder` é Winterspell nº 7. **"Igual à main" não é uma regra que se possa escrever**: a escolha do
   Lorcast coincide com "a mais antiga" em 45 de 98 amostras, com "a mais nova" em 36 e com nenhuma das duas
   em 17, e a regra acima coincide com a dele em 83 de 115 nomes de mais de uma impressão; os 32 restantes são
   gosto do Lorcast, sem regra, e reproduzi-los pediria chamar a API em cada nome, que é o que o catálogo existe
   para não fazer. Linhas antigas de buscas pela API podem aparecer no lugar da escolhida até saírem (30 a 45
   dias, veja o apagamento acima). A busca pela API, que vale sem catálogo, não mudou. O `CardPrintingsService`
   não trata o Lorcana, então o catálogo não perde nada que o import use. Contra a API (na carga real): "elsa"
   14 contra 15 (a API repete "Elsa - Ice Maker"), "mickey" 33 contra 33, "stitch" 17 contra 17, "maleficent"
   17 contra 17 e "mouse" 67 contra 67.

O import usa a mesma busca. `CardPrintingsService`, a validação de formato da BP-58 e a preferência de
impressão do Pokémon não mudam.

Termo de 1 ou 2 letras não tem trigrama: a consulta lê as linhas do jogo (a rota de busca exige 3 letras; só o
import e termos de pontuação chegam lá). Com as colunas geradas abaixo o custo caiu, mas continua lendo as
linhas: "a" custa, antes e depois, 290 e 70 ms no Magic, 302 e 26 ms no Yu-Gi-Oh!, 203 e 28 ms no Pokémon, e "ab"
no Magic 124 e 19 ms; o planner não usa o índice de trigramas nesses termos.

### Colunas de dobra e índice de trigramas na busca (`pg_trgm`)

A busca casa o nome sem acento e sem caixa (`lower(translate(name, ...)) LIKE '%termo%'`, e o mesmo para
`name_en`). Sem índice, lia todas as linhas do jogo, e com um índice sobre a expressão ainda recalculava o
`translate` e o `lower` das linhas que casavam e da ordenação ("dra" no Yu-Gi-Oh!, 1.200 cartas). O
`037-card-trigram-search.xml` tem quatro changeSets, todos com rollback (`run_migrations.py rollbackCount 4`;
`DROP EXTENSION` sem `CASCADE` recusa se algo depender da extensão):

- **067** cria a extensão `pg_trgm` dentro de um bloco `DO ... EXCEPTION WHEN OTHERS`: sem permissão, só avisa
  no log e o changeSet passa.
- **068** cria dois índices GIN sobre a expressão do nome e do `name_en`; **070** os substitui por dois índices
  nas colunas (abaixo). As duas têm a precondição "a extensão existe **e** a classe de operador `gin_trgm_ops`
  é visível ao usuário" (uma extensão em outro schema, fora do `search_path`, passaria na primeira e derrubaria o
  `CREATE INDEX`), com `onFail="CONTINUE"` e `onError="CONTINUE"`: sem isso o changeSet é **pulado, sem ser
  marcado como rodado**, o deploy sai 0 e a busca segue sem índice (só mais lenta); o deploy seguinte tenta de
  novo. Para ligar depois, quem tiver permissão roda `CREATE EXTENSION pg_trgm;` no banco e faz o deploy.
- **069** põe `fillfactor = 70` em `card` e acrescenta as colunas `name_fold` e `name_en_fold`
  (`GENERATED ALWAYS AS (lower(translate(...))) STORED`, a mesma expressão do `fold` do `card.py`). Sem
  precondição: a busca lê as colunas com ou sem extensão. A API fica parada durante as migrations (workflow),
  então o `ALTER TABLE` não briga com as conexões dela. O `fillfactor` deixa folga na página para a regravação
  de cada carga (`fetched_at`) ficar na mesma página (atualização HOT) sem reescrever os índices: com 3 cargas
  completas do Magic (35.062 cartas) e um vacuum entre elas, 2% das atualizações são HOT com 100, 29% com 85,
  **62% com 70** e 100% com 50; a tabela fica em 1,42 vez o tamanho de uma carga com 70 (1,71 sem folga).
- Nenhuma query de escrita muda (a coluna gerada não entra no `INSERT`); a consulta de busca e a do import
  (`LIST_CARDS_NAMED`, por nome exato, com o `LIKE` mantido para o GIN achar as linhas) leem as colunas.

Sem a extensão, só o 067 avisa e o 068/070 são pulados. Com um usuário **sem** permissão para criar a extensão
e com a extensão criada em outro schema, o `update` saiu 0 nos dois casos, sem índice, e a busca funcionou
(testado com um papel sem privilégios, em bancos de teste).

Medidas (mesma máquina, mesmo banco `card` de mais de 110 mil linhas, dos sete jogos; `CardsService.search` inteiro,
mediana de 9 buscas; antes = commit anterior com os índices da 068, depois = colunas e índices da 070):

| Busca | antes | depois |
|---|---|---|
| Yu-Gi-Oh! `dra` | 51,5 ms | **12,3 ms** |
| Pokémon `pik` | 10,5 ms | 7,3 ms |
| Magic `bol` | 10,2 ms | 11,1 ms |
| Lorcana `mic`, One Piece `luf`, Riftbound `jin`, Digimon `agu` | 7,1; 10,1; 3,2; 4,6 ms | 4,9; 4,7; 3,0; 4,1 ms |
| `%%%` no Pokémon, Magic, Yu-Gi-Oh! | 104; 116; 139 ms | 15; 16; 15 ms |
| `e e` | 57; 35; 60 ms | 15; 16; 14 ms |
| `e_e` | 124; 126; 125 ms | 17; 19; 19 ms |
| `---` | 108; 116; 138 ms | 14; 15; 16 ms |

O banco ficou com `card` de 23 para 30 MB (as duas colunas e a folga do `fillfactor`) e 42 para 49 MB com os
índices (GIN do nome 6,0 para 6,2 MB e do `name_en` 1,6 para 1,6 MB). A 069 levou 1,5 s e a 070 0,4 s nessas 110 mil
linhas. A escrita de uma carga do Magic (35.062 cartas, em lotes de 1.000 com `execute_batch`) leva 4,6 s,
contra 27 s uma instrução por carta, numa ida e volta de 1,5 ms; com `fillfactor` 70 a regravação leva 5,3 s.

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

As migrations rodam na EC2 com o `DB_USER` do `.env` da API. O `docs/infraestrutura.md` lista o master do RDS
(`postgres_admin`, RDS PostgreSQL 18, papel `rds_superuser`) como esse usuário, o que indica que ele pode criar a
`pg_trgm`, mas isso é evidência e não prova: por isso o desenho não derruba o deploy se não puder.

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
- **Estorno na hora (BP-70):** quem cancela a própria inscrição paga (`DELETE /tournaments/{id}/registrations/me`) e
  o organizador que tira um jogador (`PATCH .../registrations/{id}` com `status: cancelled`) disparam o estorno
  integral logo depois de gravar o cancelamento, fora de qualquer trava, com motivo `player_cancelled` ou
  `removed_by_organizer` e a mesma chave de idempotência do webhook (`refund-{payment_id}`), que agora também é a do
  cancelamento do torneio: dois caminhos no mesmo pagamento viram um estorno só no Mercado Pago. Falha do gateway
  não desfaz o cancelamento nem muda a resposta (204/200): grava `refund_status = failed` e a conferência diária
  alerta. Sem pagamento aplicado (grátis, `held`, `awaiting_payment`) ou com estorno já marcado, não chama o gateway.
  Depois do início do torneio as duas rotas respondem 409 (BP-75), então ninguém é estornado por elas nessa fase. O
  cancelamento do torneio estorna também quem cancelou ou foi tirado antes e ficou sem estorno.
- **Conferência diária** (`src/jobs/reconcile_payments.py`, 06:00 de Brasília, job `RECONCILE` do `workflow.yml`
  por `schedule`): confere e só estorna dois casos, o pagamento em duplicidade e a vaga devolvida que ficou sem
  estorno (os dois últimos itens desta lista). Procura, nas inscrições pagas, (a) pagamento aprovado em
  inscrição cancelada, sem estorno e sem pagamento aplicado (últimos 7 dias, até 200); (b) estorno marcado `failed`
  (últimos 60 dias, até 100); (c) inscrição confirmada sem pagamento aprovado ou cujo pagamento está `refunded`,
  `charged_back` ou `cancelled` no Mercado Pago (últimos 60 dias e só as feitas desde `CHECKOUT_LIVE_SINCE`, 28/10/2026
  20:15 -03:00, o merge da BP-55: provisório, está no serviço; até 300). As mais novas vêm primeiro e cada lista tem o
  próprio limite. Cada achado é uma linha ERROR (inscrição,
  torneio, pagamento e tipo, sem token); loja sem token ou Mercado Pago fora do ar também é achado
  (`could_not_check`). Com achado, ou com um limite atingido (ERROR "cobertura parcial, N inscrições não conferidas"), sai com
  código 1 e a execução do GitHub Actions fica vermelha; sem achado sai com 0 e escreve um resumo. Rodar à mão: `python src/jobs/reconcile_payments.py`.
- **Duplicidade pela conferência (BP-70):** o webhook estorna o duplicado na hora (caso comum). A conferência pega o
  que ele não pegou: nas inscrições que aplicaram um pagamento (confirmada, com check-in, aguardando lista, ou
  cancelada, estornada ou não), dos últimos 60 dias e desde `CHECKOUT_LIVE_SINCE`, até 300 por execução e as mais novas
  primeiro, busca no Mercado Pago os pagamentos pela `external_reference` e estorna todo `approved` que não é o
  `payment_id` gravado e sem nada devolvido, com motivo `duplicate_payment` e chave `refund-{payment_id}`; o jogador
  é avisado. Antes de estornar relê a inscrição: se ela não segura mais pagamento, ou segura este, não estorna.
  Estorno recusado é achado `duplicate_refund_failed` (ERROR e saída 1). O que passou do limite sai no
  ERROR "cobertura parcial, N inscrições não conferidas", cada inscrição contada uma vez mesmo se cortada de duas
  listas. As listas (a), (b) e (c) continuam só alertando.
- **Vaga devolvida sem estorno pela conferência (BP-70, emenda 1):** inscrição `cancelled` com `payment_id` e sem
  `refund_status` (o processo caiu entre o cancelamento e o gateway), feita desde `REFUND_ON_THE_SPOT_SINCE`
  (provisório, 11/11/2026, está no serviço: trocar pela hora do deploy da BP-70), últimos 60 dias, até 100. A
  conferência relê a linha e estorna pelo mesmo caminho do estorno na hora, chave `refund-{payment_id}`, motivo
  `registration_cancelled` ("Sua inscrição foi cancelada.", porque a linha não diz quem cancelou) e aviso ao
  jogador. Estorno recusado é achado `given_back_refund_failed` e a linha fica `failed` (lista b).
- **Valor no aviso de estorno (BP-70, emenda 1):** nos motivos `player_cancelled`, `removed_by_organizer` e
  `registration_cancelled` o sino e o e-mail dizem também "R$ 42,80 serão devolvidos na forma de pagamento usada.",
  com o `total_due` do torneio (inscrição mais taxa, uma vez só): o pagamento da vaga foi conferido contra esse
  total e a taxa de inscrição trava quando as inscrições abrem. Torneio grátis, ou qualquer outro motivo (o valor
  do pagamento estornado não é conhecido), sai sem a frase do valor.
- **Reinscrição com estorno falho (BP-70, emenda 1):** quem tem a inscrição com `refund_status = failed` recebe 409
  (`reason: refund_pending`, "Seu estorno ainda não foi concluído. Fale com o organizador antes de se inscrever de
  novo.") e a linha não muda: reativar apagaria a marca do estorno que falta.
- **Conexão perdida com o Mercado Pago (BP-71):** quando o Mercado Pago recusa o token da loja (401 ou 403 no
  checkout ou no estorno, ou a renovação do token recusada), o back grava `reconnect_required_at` na conta
  (`company_payment_account`), numa escrita curta própria e fora da trava da inscrição; 5xx, 429 e erro de rede não
  marcam nada e seguem como 503. Só a conta que ainda guarda o token recusado é marcada. Com a marca, a inscrição
  paga (`POST /tournaments/{id}/registrations`, quando a vaga seria cobrada) e o checkout
  (`POST .../me/checkout`) respondem 409 `reason: "payment_account_disconnected"` ("O pagamento online desta loja
  está indisponível no momento. Tente mais tarde ou fale com o organizador.") sem consultar o Mercado Pago, e criar, editar ou abrir torneio pago responde o mesmo 409 ao organizador ("A conexão da loja com o
  Mercado Pago caiu. Reconecte em Minhas lojas."). `GET /organizers/me/companies/{id}/mercado-pago` ganha
  `needsReconnect`. Só a primeira marca de cada queda avisa o organizador, uma vez, no sino (tipo
  `payment_connection_lost`, link para Minhas lojas) e por e-mail. Reconectar pelo OAuth grava os tokens novos e
  limpa a marca.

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

# BattleZone API

Padrões de código e camadas: [CLAUDE.md](CLAUDE.md). Rodar a API, o lint e os testes:
`pipenv run local-start`, `pipenv run lint`, `pipenv run test-unit` e `pipenv run test-e2e`
(o e2e precisa do `.env` carregado e de um Postgres migrado; sem isso ele pula em silêncio).
Um teste que passa de 120 s (`faulthandler_timeout` no `pytest.ini`) derruba a execução inteira com a pilha de todas as
threads e o nome do teste; o resumo dos testes anteriores se perde, então leia a saída, não o resumo.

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

## Conteúdo recusado: nomes e imagens (BP-73)

**Nomes.** Todo nome público (conta, jogador, organizador, loja, torneio, decklist salva) passa por
`application/domain/moderation/offensive_names.py`; a lista de termos, por categoria (palavrão, nazismo, racismo,
xenofobia, homofobia, crime grave), fica em `offensive_terms.py`. Os erros são 422 do Pydantic, escolhidos pelo
`type`, nunca pelo texto: `offensive_name` (palavra ofensiva), `hidden_characters` (tab, quebra de linha, controle ou
invisível), `no_visible_letter` (sem letra ou número, ou abaixo do mínimo de visíveis; o mínimo vai em
`ctx.min_visible`) e, só nos campos de texto da decklist, `control_character`.

O filtro tira acento, troca alguns números e símbolos por letra (`0→o 3→e 4→a 5→s 7→t @→a $→s`), aceita letra
repetida, lê a maiúscula de alfabeto matemático e a letra cercada ou quadrada, e lê cirílico e grego que parecem
latinos só dentro de uma palavra que já tem letra latina. O `1`, o `!` e o `|` ficam no texto: o padrão de cada termo
aceita qualquer um deles no lugar de `i` e de `l`, sem leituras e sem teto ("Hit1er", "H!tler", "Pedof11o"). O termo é
uma palavra inteira do nome, exceto uma lista curta (`CONTAINED_TERMS`) que também vale dentro da palavra
("AdolfHitler99"), e ali cada letra do termo só pode se repetir ("Hannigan" e "Nigeria" passam).

O nome (e o texto longo) é varrido em até **seis textos**, cada um por um disfarce que passa sem ele: (1) como está; (2) com as letras
soltas juntadas ("h i t l e r"), `1`, `!` e `|` valendo como letra; (3) com `!` e `|` como espaço e as soltas juntadas;
(4) o mesmo sem o `1` como letra ("Time 1! s h i t!"); (5) sem as marcas que fecham a palavra ("j | g a b o o!"); (6)
com as peças curtas coladas ("Hit ler", "Hit.ler", "Pe do fi lo"). As corridas de letras soltas também são lidas sem
até 2 letras sobrando nas pontas ("A p u t a"). Caracteres invisíveis (categorias Cf, Mn e Cn, e os preenchimentos) são
apagados antes de comparar; separadores de linha e de parágrafo (Zl, Zp), controles que não são espaço (Cc), os
preenchimentos, o `Cn` e a ligadura que o NFKD expande para mais de 3 caracteres (a U+FDFA vira 18) são conferidos dos
dois jeitos, apagados e como espaço ("Hi" + ligadura + "tler" e "Maria" + separador + "Puta" caem). Toda corrida de
caracteres que nenhum padrão lê vira um espaço, então um nome de 255 caracteres é um texto de 255 no máximo.
`1488` e "14 88" só valem como números inteiros do nome ("Torneio 88" passa). `ALLOWED_WORDS` (fodder, he11, he!!, he||,
hei!, hei1) são palavras reais que o leet pegaria: passam sozinhas, e é uma decisão fácil de desfazer (apague a
palavra); "Naz!" e "Pak!" não estão nela, por decisão do dono da lista (nazismo e xenofobia não mudam).
"hei" seguido só de dígitos, dois ou mais ("Hei11", "Hei123", "Hei2024"), é um nome (`HEI_AND_DIGITS`), a não ser que os
dígitos tragam 14, 18 ou 88 ("Hei88", "Hei1488", "Hei2018": `HATE_NUMBERS`, só em nome; em texto longo os números-código
não contam); "Hei1l" e qualquer letra entre os dígitos seguem recusados. A frase
real de duas palavras curtas "via do" (`UNJOINED_PHRASES`) não é colada pela cola de peças; a mesma frase sem espaço
ou soletrada letra a letra continua caindo. Um dígito ou símbolo que fica sozinho ("5 hit", "Shi 7") não é peça.
O texto lido tem no máximo 2000 caracteres (`MAX_SEARCHED`): acima disso o filtro levanta `ValueError`, e os esquemas
seguram o tamanho (30, 160, 255, 1000) antes de chamá-lo, para o custo nunca depender do que foi enviado. Todo nome precisa de ao menos uma letra ou um número (`EMOJI_ONLY_NAMES_ALLOWED = False` em
`common_schemas.py`; ponha `True` para aceitar nome só de emoji). Nome que não deve ser recusado entra em `COMMON` de
`tests/unit/models/test_offensive_names.py`: se um cair, ajuste o filtro, não a lista.

**Textos longos** (descrição do torneio, descrição do prêmio, rua e cidade da loja, bio, nota de crédito) passam pelo
mesmo filtro (`find_offense_in_text`), com o mesmo `offensive_name` e o `loc` do próprio campo. O texto é lido inteiro,
sem janelas, com teto de 2000 caracteres. Quando o termo é achado a tempo (60 ms), o `ctx` do erro leva `excerpt` (o
trecho, de um dezesseis avos do texto) e `end`. Tab, quebra de linha e `\r` continuam permitidos neles (descrição tem
parágrafo); a bio os troca por um espaço, uma corrida de cada vez (tab, `\n`, `\r`, U+2028 e U+2029), e os 160
caracteres contam sobre o texto aparado. Mais de 1.280 caracteres (8 x 160) é `string_too_long` antes de qualquer troca:
quem manda tanto não está mandando uma bio, e o custo não depende do que foi enviado. A bio segue a regra dos textos
longos e não a dos nomes: LRM e RLM (U+200E, U+200F) e o ZWJ passam ("x" + LRM + "y" é aceito), e também o que um nome recusa
e um texto longo aceita: U+2060, U+FEFF, U+061C, U+2061, U+206A, U+180E e dois ZWSP seguidos voltam como foram enviados. NUL e os outros
controles, surrogate solto, não-caracteres e os bidi de embutir, sobrepor e isolar são recusados (`hidden_characters`)
depois do palavrão. Tag (U+E0000 a U+E007F) só vale como parte das três bandeiras que existem como emoji (Inglaterra,
Escócia e País de Gales: a bandeira preta, as tags `gbeng`, `gbsct` ou `gbwls` e o cancelar), nos nomes e nos textos;
qualquer outra fila de tags, tag solta ou sem o cancelar é recusada, porque é um jeito de escrever um texto que não
aparece (um termo em tags depois de "Maria " é `hidden_characters` em nome, bio, descrição, rua, cidade, prêmio e nota).
O nome do perfil e o da decklist voltam sem os espaços das pontas e o limite conta o nome aparado; o nome do organizador,
da loja e do torneio não é aparado no back (a tela o apara com `trimName`), então lá o limite (255) conta o que foi
enviado. Os números que são código num nome ("1488", "14 88") não contam, porque num endereço ou num preço
são só números. A descrição do torneio tem no máximo 1000 caracteres (`MAX_DESCRIPTION_LENGTH`; a coluna é TEXT, o
limite é só do schema): uma descrição antiga com 1001 a 2000 caracteres volta no formulário e o `PUT` completo a
recusa com `string_too_long` até o organizador aparar (sem migração). A lista de prêmios tem no máximo 5.
Pior caso medido, com todas as letras dos termos (os piores textos que a busca por colina achou, mínimo de 15 chamadas,
máquina quieta, colina de 40 s da 8ª rodada): nome de 255 caracteres, 6,5 ms; texto de 1000 caracteres, 28,9 ms;
achar o trecho do termo nesse texto, 38 ms, para um orçamento de 60 ms. O custo é igual
para o nome limpo e para o hostil: o que muda o tempo é o tamanho, que os esquemas seguram antes do filtro.

**Imagens.** Os três uploads (perfil, loja, torneio) conferem tamanho (413 `too_large`), tipo e primeiros bytes
(415 `invalid_format`) e passam pelo NudeNet (`nudenet`, no próprio processo; o modelo carrega no primeiro upload).
Nudez recusa com 422 `unsafe_image`; se o modelo falhar, 503 `moderation_unavailable` e nada é gravado. As classes e
o limiar ficam em `image_moderation_service.py`; a parte comum dos três uploads, em `public_image_storage.py`.

O tamanho é lido do cabeçalho (`utils/image_dimensions.py`) antes de decodificar: acima de 8192 px no maior lado, ou do
teto de pixels da **classe** do arquivo, é 415 `too_many_pixels` (e um cabeçalho ilegível, 415 `invalid_format`). Um
pedido custa *pixels x bytes por pixel da classe*, e a classe muda o custo (o decodificador e o codificador guardam coisas
diferentes), então cada classe tem o teto que a mantém em cerca de 210 MB ou menos num pedido só:

| classe | teto | bytes por pixel | medida do dev, Windows / Linux (um pedido sozinho) | medida da banca (11ª rodada), Windows / Linux |
|---|---|---|---|---|
| PNG de 8 bits parado (RGBA, entrelaçado, paleta com `tRNS`; o APNG é recusado, abaixo) | 25 MP (`MAX_PIXELS`) | 8,0 | +200 / +191 MB | RGBA +200 / +191 MB |
| JPEG de linha de base com todas as componentes na primeira varredura (qualquer número de componentes, EXIF, intervalos de reinício) | 25 MP | 6,0 a 6,9 | +150 / +143 MB (24 MP: +144 / +138) | 4:4:4 +150 / +143 MB |
| JPEG progressivo (`SOF2` e `SOF10`) **ou de varreduras separadas** (`SOF0`/`SOF1` cuja primeira varredura traz menos componentes que o quadro), qualquer número de componentes | **16 MP** (`MAX_PIXELS_PROGRESSIVE`) | 9 a 12 | 4:4:4 +144 / +138 MB; CMYK e YCCK +176 / +168 MB | 4:4:4 +142 / +138; CMYK +176 / **+195** MB; varreduras separadas a 4000x4000, até +173 / +195 (a 25 MP: +275, 11 bytes por pixel) |
| WebP sem transparência | 8 MP (`MAX_PIXELS_HEAVY`) | 24,5 | +48 a +56 / +46 a +54 MB (o que só cabe na qualidade 40: +53 / +51) | +197 / +188 MB |
| WebP com transparência (também lossless e animado) | **5 MP** (`MAX_PIXELS_WEBP_ALPHA`) | 36 a 42 | +190 / +184 MB | +190 / **+211** MB (alfa `x^y`) |
| PNG de 16 bits por cor | 8 MP (`MAX_PIXELS_HEAVY`) | 16,0 | +128 / +122 MB (RGB: +96 / +92) | +128 / +122 MB |
| PNG animado (APNG: chunk `acTL` antes do `IDAT`, mesmo de 1 quadro) | **recusado**, 415 `invalid_format` | 16 | — | a 25 MP, +378 a +409 MB; recusado, +0 |
| JPEG com mais de 100 varreduras (`MAX_JPEG_SCANS`) | **recusado**, 415 `invalid_format` | — | — | cada varredura custa ~2,1 ms a 16 MP: 2 MiB de 66 a 71 mil varreduras seguravam a vaga única por 100 a 173 s; recusado, +0 |

O que mudou na 11ª rodada: o WebP com transparência custa 36 a 42 bytes por pixel (o alfa é gravado sem perda) e o JPEG
progressivo 9 a 12 (guarda os coeficientes da imagem inteira), por isso os tetos de 5 e de 16 megapixels; 24,5 bytes por
pixel é o custo de um WebP *sem* alfa. **Qualquer formato novo ou variante nova entra nesta tabela antes de entrar no
aceite**: pixels x bytes por pixel, no máximo cerca de 210 MB. Na Emenda 11 entraram três variantes que a tabela não tinha:
o APNG (16 bytes por pixel, e o arquivo gravado perde a animação de qualquer jeito) é recusado sem decodificar
(`is_animated_png`, que anda pelos chunks: a palavra `acTL` dentro de um `tEXt` ou de um `IDAT`, ou um `acTL` depois do
`IDAT`, não conta); o JPEG de linha de base com as componentes em varreduras separadas entra na classe do progressivo,
porque o libjpeg guarda os coeficientes da imagem inteira quando a primeira varredura traz menos componentes que o
quadro; e o JPEG com mais de 100 varreduras é recusado sem decodificar (a contagem é crua, os bytes `FF DA` no arquivo
inteiro: toda varredura real tem um, nunca conta menos; uma foto tem de 1 a ~15 e o pior aceito, 100 a 16 MP, custa ~0,44 s).
O JPEG que guarda a imagem inteira se conhece pelo marcador do primeiro quadro e pela primeira varredura
(`keeps_whole_picture`, que anda pelos segmentos: os bytes `FF C2` ou `FF DA` dentro de um comentário ou de uma miniatura
não valem). O WebP com
transparência só se conhece depois da decodificação (`_decode`: vale o que o decodificador produziu, com quatro canais e
algum pixel não opaco; o flag de alfa do cabeçalho é só uma dica, e um alfa todo 255 não conta como alfa): o 415 sai depois
de decodificar e antes do modelo e do codificador, e a decodificação sozinha é barata (um WebP com alfa de 2237x2237
respondeu 415 em 0,34 s no servidor real, com pico +39 MB acima da base; o de 2828x2828, 0,53 s e +65 MB; o de 3162x3162,
415 pelo cabeçalho, 0,17 s e +0). Um JPEG progressivo de 4001x4000 e um PNG de 16 bits de 3163x3163 respondem 415 pelo
cabeçalho (+1 e +0 MB, 0,1 s). Ficam aceitos: a foto de celular de 12 MP (4000x3000) em linha de base e em progressivo, o
JPEG de linha de base de 24 MP, o PNG RGBA de 5000x5000, o WebP sem alfa de 2828x2828 e o WebP com alfa de 1500x1500 e de
2236x2236: os sete responderam 204 juntos no servidor real. Fica recusado, por conta: JPEG progressivo acima de 16 MP e WebP
com alfa acima de 5 MP; não existe um teto menor que não recuse a foto de celular, e nenhum dos dois é foto de celular nem
arte de torneio. A imagem é reduzida a 1024 px no maior lado antes do modelo (o NudeNet completa a imagem até um quadrado do
maior lado, e uma faixa de 32000x2000 chegava a 3,4 GB). A tela só envia 512 px e 1500 px; só a API alcança esses tetos.

**A conta da memória** fecha pela estrutura, não por exemplos de arquivo, enquanto toda classe aceita estiver na tabela
acima (as três que faltavam reabriram a conta na 11ª rodada da banca): há **uma vaga só** (`MAX_CONCURRENT = 1`), então só
uma imagem é decodificada, examinada e codificada por vez no processo inteiro, e o pico é *base + entradas + um pedido*:
**146 MB** de base (o processo com o modelo carregado: 146 a 147 MB em cada servidor novo desta rodada) + **91 MB** de
entradas (até 45 envios de 2 MiB lidos antes da fila: as 40 threads do servidor e 5 de folga) + um pedido de **até
~210 MB, por classe** (a tabela acima; o pior medido, 211 MB) = **448 MB**, com folga de 32 MB sob os 480 MB que o
servidor pode usar. Subir `MAX_CONCURRENT` reabre o pico: cada vaga a mais soma até ~210 MB. Na fila cabem 10 esperando (`MAX_WAITING`): o 12º envio
recebe na hora 503 `moderation_unavailable`, e quem espera mais de 15 s (`SLOT_WAIT`) também.

Medido na 11ª rodada de dev, **no servidor real** (uvicorn com o NudeNet carregado, base 146 a 147 MB; pico = *working
set* máximo do processo, um servidor novo por linha, tudo por HTTP, a máquina com a CPU em 100% por outros processos):

| 45 envios ao mesmo tempo (salvo onde dito) | pico | 204 / 503 | resposta mais lenta |
|---|---|---|---|
| 45 PNG de gradiente de 1,83 MB | 420 MB | 7 / 38 | 18,7 s |
| 45 PNG de gradiente de 0,65 MB | 384 MB | 5 / 40 | 16,4 s |
| 45 PNG RGBA de linhas iguais (0,13 MB) | 357 MB | 6 / 39 | 20,5 s |
| 45 PNG de 1,83 MB com EXIF de orientação 6 | 410 MB | 4 / 41 | 18,8 s |
| 2 WebP (o que só cabe na qualidade 40) + 43 PNG de 1,83 MB | 425 MB | 6 / 39 | 18,8 s |
| 12 WebP (idem) + 33 PNG de 1,83 MB | 259 MB | 8 / 37 | 20,1 s |
| 8 WebP com alfa de 2236x2236 + 37 PNG de 1,83 MB | 405 MB | 6 / 39 | 17,0 s |
| 45 WebP com alfa de 2236x2236 | 341 MB | 5 / 40 | 20,2 s |
| 45 WebP animados com alfa de 2236x2236 | 383 MB | 3 / 42 | 20,2 s |
| 45 JPEG progressivos CMYK de 4000x4000 | 368 MB | 12 / 33 | 13,4 s |
| 45 JPEG progressivos 4:4:4 de 4000x4000 | 356 MB | 11 / 34 | 9,7 s |
| 45 JPEG de linha de base de 25 MP | 361 MB | 12 / 33 | 6,6 s |
| 45 PNG de 16 bits de 2828x2828 | 317 MB | 9 / 36 | 16,4 s |
| um pedido do pior de cada classe da tabela + 39 PNG de 1,83 MB | 418 MB | 8 / 37 | 16,7 s |
| **100** PNG de 1,83 MB | **494 MB** | 10 / 90 | 17,4 s |

Nenhum 504, nenhuma pasta com arquivo acima de 4 MiB, e o `GET /tournaments` de uma página sem imagem respondeu em no
máximo 1,5 s durante as rajadas. O maior pico das rajadas de 45 foi 425 MB, abaixo do alvo de 450 e dos 480. A banca, na 11ª rodada, mediu o
mesmo: rajada de 45 com pior pico 428 MB (PNG de gradiente de 1,83 MB) e resposta mais lenta 25,5 s (2 WebP na qualidade 40
+ 43 PNG); 100 envios, 474 MB (8 aceitos, 92 recusados); os 415 sem custo (WebP com alfa de 2237x2237, 0,15 s e +40 MB; de
2828x2828, +66; progressivo de 4001x4000, +0). "Sem custo" é de memória: um JPEG de 2 MiB com muitos segmentos
pequenos antes do `SOS` gasta de 0,2 a 0,3 s de CPU lendo os cabeçalhos antes da vaga, sem decodificar, abaixo do teto
de 0,5 s. **O que a conta
não cobre:** mais de 45 envios ao mesmo tempo. **100 envios de 2 MB chegaram a 494 MB (10 aceitos, 90 recusados com 503):
a conta cobre até 45, e acima disso o que limita é o `limit_conn` do nginx, por IP** (cada requisição enfileirada a mais guarda até 1 MiB no
arquivo temporário em memória do Starlette, que lê o corpo antes de qualquer dependência; um teto de requisições em
andamento na aplicação seria um middleware ASGI novo, mais código e risco que uma linha de `limit_conn`). O passo é do
dono, ao lado do `client_max_body_size`: um `limit_conn` por IP nas rotas de imagem (`docs/infraestrutura.md`, seção 6).
Também fora da conta: a máquina de produção (uma t3.micro com 1 GB, que **não foi medida**: o tempo lá pode ser até o
dobro do daqui). O teto é **por processo**, então com N workers do uvicorn ele sobe para N vezes; dividir o limite entre
processos pede memória compartilhada ou um serviço externo, que é infra.

Um pedido sozinho, em processo (detector falso, pico acima do processo), por classe e no teto: PNG RGBA de 25 MP, 1,6 s;
PNG entrelaçado RGBA de 25 MP, 2,0 s; JPEG de linha de base de 25 MP, 0,2 s; JPEG progressivo 4:4:4 de 4000x4000, 0,3 s;
JPEG progressivo CMYK de 4000x4000, 0,45 s; WebP sem alfa de 2828x2828, 0,6 s (0,8 s na qualidade 40); WebP com alfa de
2236x2236, 1,3 s (animado, 1,4 s); PNG de 16 bits de 2828x2828, 0,6 s. Todos abaixo de 205 MB no Windows e de 215 MB por
`VmHWM` no Linux (`python:3.13`). Um JPEG de 12 bits de precisão não é lido pelo decodificador (415 `invalid_format`).

O arquivo gravado é a imagem codificada de novo a partir dos pixels (sem EXIF, sem comentário, sem nada depois do fim da
imagem; a transparência de um PNG e de um WebP fica; o JPEG é lido com três canais). Antes disso a orientação do EXIF
(JPEG, `eXIf` do PNG, `EXIF` do WebP) é aplicada aos pixels, então a foto do celular fica em pé. O arquivo tem no máximo
4 MiB (`MAX_STORED_BYTES`): o PNG tem uma tentativa só, a compressão 6 (a padrão do zlib; a 9 levava 46 s num PNG de
ruído de 1 bit de 2 MB e a 6 leva de 2,6 a 4,9 s); o JPEG (qualidade 95, 85, 75 e 60) e o WebP (90, 75, 60 e 40) tentam a
primeira, depois a última (se nem ela cabe, 413 `too_heavy` na hora) e depois as do meio, em ordem, e o arquivo é a
primeira que cabe nessa ordem, ou a última. Efeito do nível 6: um PNG de ruído de 1 bit a partir de uns 15 megapixels,
cuja saída passa de 4 MiB, responde 413 `too_heavy` (o nível 9 o gravava, depois de 46 s). Medido na 10ª rodada de dev (PNG de 2 MB, de ruído ou
quase, um envio sozinho, com a CPU de fundo em 75 a 90% e, entre parênteses, com os 8 núcleos em 100%): ruído de 1 bit
4000x3900, 2,8 s (4,9 s, 413); 8000x2000, 2,6 s (4,7 s, 413); 2 bits 2800x2800, 1,6 s (2,0 s); 4 bits 2000x2000, 0,9 s
(1,1 s); esparso a 3% 5000x5000, 0,8 s (0,9 s); linhas repetidas 4000x6000, 1,7 s (2,7 s). Dois PNG de ruído de 1 bit ao
mesmo tempo terminam em 8,5 s, e um PNG legítimo enviado junto recebe 204 (6,3 s). O pior serviço medido na 10ª rodada de dev é
o WebP de 2828x2828 que só cabe na qualidade 40 (quatro codificações): 6,2 s, ou 10,2 s com a CPU em 100%; um WebP de 2829
de lado ou mais responde 415 na hora. O pior caso de uma resposta é a espera pela vaga (`SLOT_WAIT`, 15 s) mais esse
serviço: cerca de 25 s sob carga total (nas rajadas de 45 no servidor real a mais lenta foi 20,5 s; a da banca, 25,5 s), e
vale porque o teto de 100 varreduras impede um JPEG de segurar a vaga por mais tempo, **abaixo do alvo de 30 s**, que é metade dos 60 s do nginx (o `proxy_read_timeout`
fica no padrão) e deixa folga para uma máquina mais lenta. Um PNG
RGBA 5000x5000 de linhas iguais (0,12 MB enviado) é gravado com 0,13 MB. A gravação usa um arquivo
temporário e `os.replace`; as imagens de outros formatos do mesmo id saem depois, sob a trava do id (a foto do jogador a
segura do arquivo até a linha e a remoção). No Windows, a troca e a remoção de um arquivo que alguém está lendo repetem até
100 vezes, a cada 20 ms (`BUSY_ATTEMPTS`): com 5 vezes, 20 a 50 de 90 envios davam 500 quando 4 leitores em laço
mantinham a imagem aberta. O limite que sobra é só do Windows (o
dev): um `GET` lento mantém o arquivo aberto e um `PUT` de outro formato do mesmo id pode dar 500 depois de até 2 s; em
Linux (a produção é Ubuntu) `os.replace` e a remoção funcionam com um leitor aberto, que segue lendo.

Os três `GET` abrem o arquivo dentro do handler (`open_public_image`: tenta jpg, png e webp, em até 3 varreduras, então um
envio que troca o formato no meio não vira 404) e o entregam em fluxo, em blocos de 64 KB (`utils/image_response.py`), com
`Content-Length`, `ETag` (tamanho e data de modificação, em hex, entre aspas) e `Cache-Control: no-cache`. Com
`If-None-Match` igual ao ETag a resposta é 304 sem corpo. Quem fecha o arquivo é o gerador do fluxo (`_blocks`, no `finally`:
quando o fluxo acaba ou quando o cliente some) e o `BackgroundTask` da resposta, quando ela roda; na resposta 304 ele é
fechado antes. `If-None-Match: *` também é 304. Medido: 20 `GET` paralelos de 4 MiB custam 6 MB de pico (antes, lendo tudo, 1,6 GB com 75 MB);
100 clientes que leem 1 KB e param deixam a contagem de handles do processo parada (162, 186 e 186 depois de dois lotes) e
o arquivo pode ser renomeado logo depois; 90 envios em 6 threads, alternando JPG, PNG e WebP, com 4 leitores em laço,
3 rodadas na loja, no torneio e na foto: 0 respostas 500 e 0 respostas 404 em mais de 20 mil leituras. Um corpo maior que
3 MB é recusado (413 `too_large`) no middleware, antes do login e sem ser lido. O script de listagem (abaixo) usa os mesmos
limites de tamanho, por processo.

### Listar o que já está gravado (só leitura)

```bash
set -a; . ./.env; set +a
python src/jobs/list_flagged_content.py            # nomes e imagens da pasta de mídia (MEDIA_DIR)
python src/jobs/list_flagged_content.py --names    # só os nomes, sem carregar o modelo
```

Uma linha por item, separada por tab: tipo, id, nome (entre aspas) ou caminho, e o motivo (a categoria do termo, ou a
classe e o score da imagem). Não grava, não apaga e não avisa ninguém; sai com 0 quando terminou e com 1 quando o banco
ou o modelo falhou. As imagens são lidas da pasta `MEDIA_DIR`, então rode onde ela está (no servidor). É um processo à
parte, com o próprio modelo (~150 MB) e o próprio limite de uma vaga (`MAX_CONCURRENT = 1` por processo): o que ele gasta
soma à memória do servidor. Rode-o com o servidor parado ou fora do pico.

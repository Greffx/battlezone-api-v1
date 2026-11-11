# BattleZone API

Padrões de código e camadas: [CLAUDE.md](CLAUDE.md). Rodar a API, o lint e os testes:
`pipenv run local-start`, `pipenv run lint`, `pipenv run test-unit` e `pipenv run test-e2e`
(o e2e precisa do `.env` carregado e de um Postgres migrado; sem isso ele pula em silêncio).
Um teste que passa de 120 s (`faulthandler_timeout` no `pytest.ini`) derruba a execução inteira com a pilha de todas as
threads e o nome do teste; o resumo dos testes anteriores se perde, então leia a saída, não o resumo.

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
- O código de saída é `0` quando sincronizou, quando o catálogo estava recente e quando outra execução já
  estava rodando (o job sai sem fazer nada), e `1` em qualquer falha.
- Uma execução por vez: o job pega um `pg_try_advisory_lock`; se não conseguir, registra no log e sai.
- Um idioma que volta com menos que o piso (10.000 cartas em `en`, 5.000 em `pt`, a constante
  `CATALOG_MIN_SIZE`) ou com menos da metade das cartas da carga anterior não é registrado: o job sai com
  `1`, o catálogo antigo segue valendo e o dia seguinte tenta de novo. O piso vale também na primeira carga,
  que não tem anterior para comparar.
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

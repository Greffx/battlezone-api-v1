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

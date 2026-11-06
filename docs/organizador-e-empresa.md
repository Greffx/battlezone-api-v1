# Organizador e Empresa — Documentação Funcional

Como funciona hoje a parte da BattleZone API que cuida de contas, perfis de
organizador e lojas. Descreve o comportamento, não a implementação.

Para infraestrutura e deploy, veja [infraestrutura.md](infraestrutura.md).

---

## 1. Os conceitos

| Conceito | O que é |
|---|---|
| **Usuário** | A conta de login. Identificada pelo email, que é único. Nasce desativada e só funciona depois de confirmar o email. |
| **Organizador** | O perfil que permite a um usuário administrar lojas e, no futuro, torneios. Um usuário tem no máximo um perfil de organizador. |
| **Empresa** | A loja física. Pertence a exatamente um organizador. Identificada pelo CNPJ, único em toda a plataforma. No wireframe aparece como "loja" ou "unidade". |
| **Matriz** | A loja principal de um organizador. Existe no máximo uma por organizador. |
| **Plano** | A assinatura do organizador. Uma entidade própria, com nome, preço, periodicidade, limite de lojas e se ainda é oferecido. |

A relação entre eles:

```
usuário 1 ─── 1 organizador 1 ─── N empresa ─── 1 endereço
```

---

## 2. Entrando na plataforma

### 2.1 Cadastro

`POST /users` cria a conta. Exige nome de usuário com no mínimo cinco
caracteres, senha com no mínimo oito, telefone com no mínimo oito e um email
válido.

A conta nasce **desativada** e um email de confirmação é enviado na hora.
O email sai do endereço configurado em `EMAIL_SENDER`, através do Resend.

> Se o envio do email falhar, a conta já foi gravada e a resposta vira erro
> 500. O endereço fica ocupado e não existe endpoint de reenvio, então
> recuperar exige apagar a linha no banco. É uma fragilidade conhecida.

### 2.2 Confirmação do email

O link do email aponta para `GET /users/verify?token=...`. Ao ser aberto, a
conta é ativada.

O token dura 30 minutos.

Se o prazo passar, `POST /users/resend-verification` envia um link novo. Ele
responde 204 em qualquer caso, mesmo para um email sem cadastro ou já
confirmado, para não revelar quem tem conta na plataforma.

### 2.3 Login

`POST /login` aceita **email ou nome de usuário**, junto da senha, e
devolve o token de acesso:

```json
{
  "token": "eyJhbGciOi...",
  "token_type": "bearer"
}
```

O token vale 1 hora. Credencial errada responde 401 com a mesma mensagem,
sem dizer se o problema foi o usuário ou a senha.

Se o email e a senha estiverem certos mas a conta ainda não tiver confirmado
o email, a resposta é **403** com uma mensagem própria, para o cliente poder
oferecer o reenvio do link:

```json
{
  "resultData": {
    "code": 403,
    "description": "Email não confirmado. Verifique sua caixa de entrada ou peça um novo link.",
    "responseId": "..."
  }
}
```

A senha é conferida antes do status da conta, então quem não sabe a senha
continua recebendo o 401 genérico e não descobre que a conta existe.

### 2.4 Usando o token

Todos os endpoints de organizador e empresa exigem o cabeçalho:

```
Authorization: Bearer <token>
```

Sem ele, ou com um token vencido ou forjado, a resposta é 401.

Não existe endpoint de logout. O token é autocontido e expira sozinho, então
sair é o cliente descartar o que guardou.

---

## 3. Virando organizador

Qualquer usuário confirmado pode criar seu perfil de organizador com
`POST /organizers`. Nome, email e telefone são opcionais: o que for omitido é
herdado da conta.

A partir daí esse usuário passa a ter acesso aos endpoints de empresa. Quem
não tem o perfil recebe 403 ao tentar usá-los.

Tentar criar um segundo perfil devolve 409.

O perfil pode ser consultado em `GET /organizers/me` e alterado em
`PUT /organizers/me`.

### 3.1 Planos e o limite de lojas

Os planos ficam na tabela `plano` e são listados por `GET /plans`, que é
público para a página de preços funcionar antes do cadastro. A carga inicial
traz três:

| id | Nome | Lojas ativas | Preço | Periodicidade |
|---|---|---|---|---|
| 1 | Normal | 1 | R$ 39,00 | mensal |
| 2 | Gold | 3 | R$ 79,00 | mensal |
| 3 | Diamante | ilimitadas | R$ 199,00 | mensal |

O organizador escolhe um plano informando `planId`, no cadastro do perfil
ou em `PUT /organizers/me/plan`. Sem informar, cai no plano ativo mais
barato. Um plano com `active` falso deixa de ser oferecido, mas quem já
está nele continua.

A resposta do perfil devolve o plano inteiro, aninhado em `plan`, com o
`companyLimit`. Nulo significa sem limite.

> O limite conta apenas lojas **ativas**. Desativar uma loja devolve a vaga.

### 3.2 Rebaixar o plano

É permitido, mesmo que o organizador tenha mais lojas do que o novo plano
comporta. As lojas existentes continuam ativas e funcionando. O que fica
bloqueado é criar a próxima, até a contagem de ativas cair abaixo do limite.

### 3.3 Pagamento do plano

O gateway é o Mercado Pago (Checkout Pro), pagamento único: o plano vale 30 dias
e **não** vira assinatura recorrente.

**Estado do plano** (`GET /subscriptions/me`, calculado, nunca guardado):

| `state` | quando |
|---|---|
| `none` | o organizador não tem linha de plano (a resposta é 200 com os outros campos nulos) |
| `pending` | a linha está `pending`: nunca pagou |
| `active` | utilizável e vence em mais de 5 dias |
| `expiring` | utilizável e vence em até 5 dias (inclusive) |
| `expired` | havia plano e não é mais utilizável (status `expired`/`cancelled`, ou `expires_at <= agora`) |

A resposta traz também `daysLeft` (dias até vencer, arredondado para cima; 0 se
venceu), `canRenew` (`true` em qualquer estado menos `active`), `planName` e
`planPrice` (em reais). Os campos antigos continuam.

O fluxo, visto pelo organizador:

1. `POST /subscriptions` com o `planId`. Só abre nos estados `none`, `pending`,
   `expiring` e `expired`; em `active` responde 409 `subscription_active`.
2. Plano de preço zero (teste) só para quem nunca pagou, nos estados `none` e
   `pending`: é ativado na hora por 30 dias, sem checkout, e `checkoutUrl` vem
   nulo. Em `pending` (só abriu o checkout e desistiu), a linha vira o plano
   gratuito ativo. Em `expiring` e `expired`, 409 `trial_used`; em `active`
   vale a regra anterior, 409 `subscription_active`.
3. Plano pago: a resposta traz `checkoutUrl`, o link do checkout. Cada checkout
   grava uma linha em `subscription_checkout` (referência própria, plano
   escolhido, valor em centavos) e **não** muda o plano atual: um checkout
   abandonado não trava ninguém nem tira o plano que ainda vale. Quem não tem
   plano ganha uma linha `pending`, que não permite usar a plataforma. O link
   do checkout vale 7 dias (`expiration_date_to`): um link esquecido não
   renova nem troca o plano depois disso.
4. Depois de pagar, a pessoa volta para a página `CHECKOUT_RETURN_URL`
   (padrão: `APP_LINK` + `/planos`).
5. O Mercado Pago avisa `POST /webhooks/mercadopago`, e o plano do checkout
   passa a valer por 30 dias contados do fim do plano atual, se ainda estiver
   utilizável (renovar antes de vencer não perde dias), ou de agora. Trocar de
   plano vale na hora, sem desconto proporcional.

Plano que não pode ser usado (`none`, `pending` ou `expired`) bloqueia **criar e
editar torneios e lojas**: criar, editar, publicar e trocar a imagem do torneio;
criar, editar, ativar e trocar a imagem da loja; desfazer desativação. A
resposta é 403 com `reason: subscription_inactive` e uma frase que diz o que
fazer em cada estado:

| estado | mensagem |
|---|---|
| `expired` | "Seu plano venceu. Renove para criar e editar torneios e lojas." |
| `pending` | "Seu plano ainda não foi pago. Pague para criar e editar torneios e lojas." |
| `none` | "Você ainda não tem um plano. Escolha um plano para criar torneios e lojas." |

Continuam liberados tudo o que leva um torneio já existente adiante (iniciar,
check-in, rodadas, resultados, finalizar, cancelar, ver inscritos e as ações
sobre inscrições), desativar loja, **lançar crédito de loja** para um jogador
(ele já pagou no balcão) e **conectar a loja ao Mercado Pago**.

Pagamentos do mesmo organizador aplicados ao mesmo tempo somam todos: o
vencimento novo é calculado pelo próprio `UPDATE`, na linha da assinatura
travada, a partir do vencimento que ela tem naquele instante.

O webhook não confia no aviso recebido:

- a chamada precisa vir assinada (`x-signature`, HMAC-SHA256 com o segredo do
  webhook). Sem assinatura válida, ou com o segredo não configurado, a
  resposta é 401 e nada muda;
- o pagamento é relido na API do Mercado Pago, e só `approved` vale. O valor
  (`transaction_amount`) é comparado, em centavos, com o gravado no checkout;
  se for diferente, o erro vai para o log e nada é aplicado. Repreçar o plano
  com o checkout aberto não atrapalha, porque o checkout guarda o valor. Um
  pagamento que o Mercado Pago não encontra (como o aviso de teste do painel)
  ou que não bate com nenhum checkout responde 200 sem efeito;
- o checkout é encontrado pelo `external_reference`, a referência que a API
  gera antes de abrir o checkout;
- o Mercado Pago reenvia avisos: o checkout é marcado como aplicado (`paid_at`,
  `payment_id`) na mesma transação que estende o plano, então um aviso repetido
  não estende de novo. Se o Mercado Pago estiver fora do ar, a resposta é 503 e
  ele tenta de novo;
- a `notification_url` de todo checkout (plano e inscrição) leva
  `source_news=webhooks`, para o Mercado Pago mandar só o formato novo (o IPN
  antigo chega sem `data.id` e é recusado com 401).

Variáveis de ambiente:

| Variável | Uso |
|---|---|
| `MERCADO_PAGO_ACCESS_TOKEN` | token da conta (o de teste começa com `TEST-`) |
| `MERCADO_PAGO_WEBHOOK_SECRET` | segredo da assinatura, gerado no painel ao cadastrar o webhook |
| `MERCADO_PAGO_NOTIFICATION_URL` | obrigatória; URL pública do webhook. Sem ela a notificação da loja chega sem `company_id` |
| `CHECKOUT_RETURN_URL` | opcional; página de volta do checkout |

As variáveis da conta da loja (BP-55) estão em
[infraestrutura.md](infraestrutura.md#variáveis-da-conta-mercado-pago-da-loja-bp-55).

Ainda não existe: renovação automática ao fim dos 30 dias, reembolso e
estorno de plano.

---

## 4. Gerenciando as lojas

### 4.1 Cadastro

`POST /companies` cria a loja. Nome, CNPJ e endereço são obrigatórios. Email
e telefone são opcionais.

O CNPJ e o CEP podem ser enviados formatados: a API guarda apenas os dígitos,
para que a formatação nunca quebre a checagem de duplicidade. A sigla do
estado pode vir minúscula e é gravada em maiúscula.

O endereço vai aninhado no mesmo corpo, é obrigatório, e é gravado junto na
mesma transação:

```json
{
  "name": "Loja Ferro",
  "cnpj": "12.345.678/0001-99",
  "email": "contato@lojaferro.com.br",
  "phone": "5133334444",
  "address": {
    "street": "Av Ipiranga 100",
    "city": "Porto Alegre",
    "state": "rs",
    "zipCode": "90160-091"
  }
}
```

### 4.1.1 Coordenadas do endereço

A tabela `address` guarda `latitude` e `longitude`. **Elas não vêm do cliente**:
o servidor geocodifica o endereço completo no Nominatim, do OpenStreetMap, na
hora de criar a loja, e de novo quando o endereço muda no `PUT`. Qualquer
coordenada enviada no corpo é descartada, para que nenhuma loja escolha a
própria posição na futura ordenação por distância.

#### Por que não é mais o CEP

A primeira versão tirava a coordenada do CEP, pela BrasilAPI
(`/api/cep/v2/{cep}`). Medido contra a API real, ela devolve o **centro do
município**, e não a posição do CEP:

| CEP | Bairro | Coordenada |
|---|---|---|
| 91240080 | Jardim Leopoldina | -30.03283 / -51.23019 |
| 91230060 | Passo das Pedras | -30.03283 / -51.23019 |
| 90160091 | Azenha | -30.03283 / -51.23019 |

Três bairros distantes, o mesmo ponto: ordenar lojas por distância não
distinguiria nada dentro de uma cidade. O Nominatim lê rua, número, cidade e
UF, e devolve pontos distintos para os mesmos endereços.

A busca é montada como `rua e número, cidade, UF, Brasil` — o campo `street`
já inclui o número, porque o formulário se chama "Rua e número" — e vai com
`countrycodes=br`, para não casar com uma rua homônima em outro país. A
política de uso do Nominatim exige um `User-Agent` que identifique a
aplicação, senão a requisição é bloqueada: ele é configurável pela variável
`NOMINATIM_USER_AGENT` e tem como padrão `BattleZone/1.0 (battlezone.net.br)`.

A BrasilAPI continua em uso, só que para o que ela faz bem: `GET /addresses/{cep}`
devolve rua, cidade e UF para preencher o formulário, **sem coordenada**.
Nesse momento a pessoa ainda nem digitou o número da casa, então geocodificar
ali seria chamada desperdiçada e imprecisa.

#### Melhor esforço, sem plano B impreciso

A geocodificação é de melhor esforço. Se o Nominatim estiver fora ou não achar
o endereço, a loja é criada do mesmo jeito com as duas colunas nulas e o erro
fica no log: cadastro de loja não quebra por causa de serviço externo.

Não existe alternativa de menor precisão: o servidor **não** cai para o centro
da cidade pela BrasilAPI. Misturar precisões faria uma loja com coordenada
grossa aparecer a uma distância errada na ordenação, e errado é pior que
ausente.

Os endereços que ficaram sem coordenada são preenchidos depois pelo script
`src/infrastructure/db/migrations/backfill_address_coordinates.py`, que aceita
o intervalo entre chamadas em segundos (mínimo de 1 segundo, que é o que a
política do Nominatim pede) e a opção `--all`, para recalcular também os
endereços que já têm coordenada — foi assim que as linhas gravadas pela fonte
antiga foram corrigidas.

As coordenadas **não aparecem nas respostas da API**. Elas existem para o
servidor ordenar por distância; o cliente não precisa do dado cru.

### 4.2 A matriz

A **primeira** loja de um organizador vira matriz automaticamente, mesmo sem
o cliente pedir.

Para trocar, basta promover outra com `PUT /companies/{id}` enviando
`isHeadquarters: true`. A anterior é rebaixada no mesmo instante, o que
garante uma matriz por organizador.

Rebaixar a matriz diretamente, enviando `isHeadquarters: false`, é recusado
com 409. A troca é sempre por promoção de outra, nunca por abandono. Isso
impede que um organizador fique com lojas ativas e nenhuma principal.

A matriz aparece primeiro na listagem. Ela não concede permissão nenhuma a
mais, nem altera o limite do plano.

### 4.3 Consulta e alteração

`GET /companies` lista as lojas do organizador logado, matriz primeiro.

`GET /companies/{id}` devolve uma loja com o endereço.

`PUT /companies/{id}` altera nome, email, telefone, endereço e a condição de
matriz. **O CNPJ não é editável**, porque é ele que identifica a empresa.

Campos omitidos mantêm o valor guardado.

### 4.4 Desativação

`DELETE /companies/{id}` **não apaga**. Ele marca a loja como inativa. O
registro permanece no banco, preservando o histórico de torneios, e a vaga
volta a contar no limite do plano.

A matriz não pode ser desativada enquanto existirem outras lojas ativas.
Nesse caso a resposta é 409, pedindo para promover outra antes. Se a matriz
for a única loja, a desativação é permitida: encerrar a operação inteira é
uma decisão legítima.

### 4.5 Isolamento entre organizadores

Um organizador só enxerga e altera as próprias lojas. Pedir a loja de outra
pessoa devolve **404**, e não 403, para não revelar que aquele identificador
existe.

---

## 5. Endpoints

| Método | Rota | Autenticado | O que faz |
|---|---|---|---|
| POST | `/users` | não | Cadastra a conta e dispara o email |
| GET | `/users/verify` | não | Confirma o email pelo token do link |
| POST | `/users/resend-verification` | não | Reenvia o link de confirmação |
| DELETE | `/users/{email}/deactivate` | não | Desativa a conta |
| POST | `/login` | não | Devolve o token de acesso |
| POST | `/organizers` | sim | Cria o perfil de organizador |
| GET | `/organizers/me` | sim | Consulta o perfil e o limite do plano |
| PUT | `/organizers/me` | sim | Altera os dados de contato |
| PUT | `/organizers/me/plan` | sim | Troca o plano pelo `planId` |
| GET | `/plans` | não | Lista os planos oferecidos |
| POST | `/companies` | sim | Cadastra uma loja |
| GET | `/companies` | sim | Lista as lojas, matriz primeiro |
| GET | `/companies/{id}` | sim | Consulta uma loja |
| PUT | `/companies/{id}` | sim | Altera uma loja |
| DELETE | `/companies/{id}` | sim | Desativa uma loja |

A documentação interativa fica em `/docs`.

---

## 6. Erros

Todos seguem o mesmo envelope:

```json
{
  "resultData": {
    "code": 403,
    "description": "O plano normal permite 1 empresa(s) ativa(s). Troque de plano para adicionar outra.",
    "responseId": "8e038ce7-3a3b-4c93-8583-edd41236c36d"
  }
}
```

| Código | Quando acontece |
|---|---|
| 400 | Email já cadastrado, token de confirmação inválido ou vencido |
| 401 | Token ausente, vencido ou forjado |
| 403 | Conta não é organizador, email não confirmado, ou plano não comporta outra loja |
| 404 | Loja inexistente ou de outro organizador |
| 409 | CNPJ repetido, segundo perfil de organizador, rebaixar ou desativar a matriz indevidamente |
| 422 | Corpo fora do formato, por exemplo CNPJ sem 14 dígitos |


> O `responseId` é gerado na hora da resposta e **não** é registrado no log.
> Ele não serve para rastrear um erro depois.

---

## 7. O que ainda não existe

Registrado para não virar surpresa.

- **Equipe e convites.** O wireframe prevê que no Gold e no Diamante o
  organizador convide outras pessoas, com permissões por loja. Hoje só o dono
  administra, e não há como duas pessoas cuidarem da mesma loja.
- **Somente leitura ao rebaixar o plano.** O wireframe diz que as unidades
  acima do limite deveriam ficar somente leitura. Hoje elas continuam
  editáveis, e só a criação de novas é bloqueada.
- **O campo `role` do usuário.** A coluna existe e é devolvida no login, mas
  nenhuma parte do código escreve nela. Está sempre nula.
- **Revogação de token.** Não há logout nem lista de bloqueio. Um token
  vazado vale até expirar, e a única saída é trocar a chave de assinatura,
  o que derruba todo mundo.
- **Reativar uma loja desativada.** Só pelo banco.

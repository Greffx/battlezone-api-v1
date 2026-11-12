# Infraestrutura & Deploy — BattleZone API

Documentação da infra de produção na AWS e do fluxo de deploy.
Conta AWS: **Battlezone** · Região: **us-east-1**

> ⚠️ **Nenhuma senha/credencial fica neste documento.** Senhas ficam apenas em variáveis de ambiente / GitHub Secrets. Onde aparece `<...>`, substitua pelo valor real (que você já tem).

---

## 1. Visão geral da arquitetura

```
                 Internet
                    │
                    ▼  (porta 80)
        ┌───────────────────────┐
        │   EC2  (Ubuntu)       │
        │                       │
        │   Nginx  :80          │  reverse proxy
        │     │                 │
        │     ▼ 127.0.0.1:8000  │
        │   FastAPI/uvicorn     │  (serviço systemd "fastapi")
        └───────────┬───────────┘
                    │  rede privada da VPC (5432, SSL)
                    ▼
        ┌───────────────────────┐
        │   RDS  PostgreSQL 18   │  (privado, não exposto à internet)
        │   banco: battlezonedb  │
        └───────────────────────┘
```

- **Internet → Nginx (80) → FastAPI (8000) → RDS (5432)**
- O RDS **não é público**: só é acessível de dentro da VPC (a EC2 é a ponte).

---

## 2. Recursos AWS

### EC2
| Item | Valor |
|---|---|
| Nome | `BattlezoneAPI` |
| SO | Ubuntu |
| Tipo | t3.micro |
| Key pair | `ec2-key-pair` |
| IP público | **muda a cada stop/start** (não há Elastic IP) |
| Acesso | EC2 Instance Connect (terminal no navegador), usuário `ubuntu` |

> ⚠️ Sem Elastic IP, o IP público muda toda vez que a instância é parada e religada. Isso quebra: DNS do domínio, secret `EC2_HOST` da pipeline e URLs por IP. Considerar alocar um **Elastic IP** para fixar.

### RDS
| Item | Valor |
|---|---|
| Identifier | `battlezonedb` (renomeado de `battlezone-db`) |
| Endpoint | `battlezonedb.cilggakky3v2.us-east-1.rds.amazonaws.com` |
| Engine | PostgreSQL 18 (db.t4g.micro) |
| Porta | `5432` |
| Banco | `battlezonedb` |
| Usuário master | `postgres_admin` |
| SSL | obrigatório (`sslmode=require`) |
| Acesso público | **Disabled** (só via VPC) |

> ⚠️ O endpoint **não tem hífen**: `battlezonedb...` (o antigo `battlezone-db...` não resolve mais após o rename).

### Security Group (inbound)
| Porta | Uso | Observação |
|---|---|---|
| 80 (HTTP) | Nginx | público (`0.0.0.0/0`) |
| 443 (HTTPS) | Nginx (futuro, com certbot) | público |
| 22 (SSH) | acesso | idealmente restringir ao seu IP; manter a regra do prefix list do Instance Connect |
| ~~8000~~ | ~~API direta~~ | **remover** — a API deve ser acessada só via Nginx |
| ~~5432~~ | ~~Postgres~~ | **remover** — o banco está no RDS, não na EC2 |

---

## 3. Acessar a EC2

Console **EC2 → Instances → `BattlezoneAPI` → Connect → EC2 Instance Connect → usuário `ubuntu` → Connect**
(terminal no navegador; não depende de chave nem do IP)

---

## 4. Conectar ao banco (RDS)

### 4.1 Via psql, de dentro da EC2

```bash
# instalar o cliente (só na 1ª vez)
sudo apt update && sudo apt install -y postgresql-client

# conectar
psql "host=battlezonedb.cilggakky3v2.us-east-1.rds.amazonaws.com port=5432 dbname=battlezonedb user=postgres_admin sslmode=require"
```
Informe a senha master → prompt `battlezonedb=>`.

Comandos úteis:
```sql
\dt                      -- listar tabelas
\d usuario               -- estrutura de uma tabela
SELECT * FROM usuario;   -- consultar
\q                       -- sair
```

### 4.2 Via DBeaver (do seu PC), com túnel SSH

O RDS é privado, então o DBeaver conecta **através de um túnel SSH pela EC2**.

**Aba SSH:**
| Campo | Valor |
|---|---|
| Use SSH Tunnel | ✅ ativado |
| Host/IP | **IP público atual da EC2** |
| Port | `22` |
| User Name | `ubuntu` |
| Authentication | Public Key |
| Private Key | seu `.pem` (autorizado no `~/.ssh/authorized_keys` da EC2) |

**Aba Main:**
| Campo | Valor |
|---|---|
| Host | `battlezonedb.cilggakky3v2.us-east-1.rds.amazonaws.com` |
| Port | `5432` |
| Database | `battlezonedb` |
| Username | `postgres_admin` |
| Password | `<senha master>` |

> Fluxo: DBeaver → SSH na EC2 → EC2 fala com o RDS pela rede privada.

---

## 5. Migrations (Liquibase / pyliquibase)

O código fica em `~/projeto/battlezone-api` na EC2. Requer **Java** (`default-jre`).

```bash
cd ~/projeto/battlezone-api
git pull origin main
source venv/bin/activate

export DB_HOST=battlezonedb.cilggakky3v2.us-east-1.rds.amazonaws.com
export DB_PORT=5432
export DB_NAME=battlezonedb
export DB_USER=postgres_admin
export DB_PASSWORD='<senha master>'

python src/infrastructure/db/migrations/run_migrations.py update      # aplica pendentes
python src/infrastructure/db/migrations/run_migrations.py status      # lista pendentes
python src/infrastructure/db/migrations/run_migrations.py updateSQL   # dry-run (só imprime SQL)
```

- O `run_migrations.py` **exige** `DB_PASSWORD` (falha com aviso se não definido — nunca hardcode a senha).
- Changelogs em `src/infrastructure/db/migrations/changelogs/`.
- Liquibase é **idempotente**: se não houver changeset novo, não faz nada.

---

## 6. Nginx (reverse proxy)

Config em `/etc/nginx/sites-available/battlezone`:

```nginx
# Este arquivo é incluído dentro do contexto http do nginx.conf.
# Não usar $request, $request_uri, $args ou $http_referer: podem conter credenciais.
log_format battlezone_safe '$remote_addr [$time_local] '
                          '"$request_method $uri $server_protocol" '
                          '$status $body_bytes_sent';

# Envios de imagem em andamento por IP (zona usada no `location` das rotas de imagem, abaixo).
limit_conn_zone $binary_remote_addr zone=upload:10m;

server {
    listen 80;
    server_name battlezone.net.br www.battlezone.net.br;

    access_log /var/log/nginx/battlezone-access.log battlezone_safe;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    # A API aceita 2 MB de imagem + formulário: MAX_REQUEST_BYTES em main.py (o padrão do nginx é 1 MB).
    client_max_body_size 3m;
    # `proxy_read_timeout` fica no padrão do nginx (60 s): o alvo da API é 30 s (pior caso medido, ~25 s; README, imagens).
    # Até 4 envios de imagem ao mesmo tempo por IP: a conta de memória da API cobre 45 envios
    # simultâneos (README, "A conta da memória"); acima disso o que limita é este `limit_conn`, por IP.
    location ~ ^/(organizers/me/(companies|tournaments)/[0-9]+/image|players/me/avatar)$ {
        limit_conn upload 4;
        limit_conn_status 503;
        proxy_pass http://127.0.0.1:8000;
    }

    location ^~ /auth/ {
        # Falhas de upstream no error_log padrão podem repetir a URL bruta com code/state.
        # Suprima só estas rotas, ou use um coletor que redija a query antes de persistir.
        error_log /dev/null;
        proxy_pass http://127.0.0.1:8000;
    }

    location / {
        proxy_pass http://127.0.0.1:8000;
    }
}
```

Ativar / aplicar:
```bash
sudo ln -s /etc/nginx/sites-available/battlezone /etc/nginx/sites-enabled/
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t              # testar config
sudo systemctl reload nginx
```

Testar:
```bash
curl -i http://localhost/status   # deve retornar 200 + header "Server: nginx" + body "Ok"
```

---

## 7. Serviço systemd (`fastapi`)

Faz a API subir sozinha no boot e reiniciar se cair. É o serviço que a pipeline reinicia no deploy.

`/etc/systemd/system/fastapi.service` (uvicorn em `main:app`, pasta `src`, porta 8000).

Comandos:
```bash
sudo systemctl status fastapi --no-pager
sudo systemctl restart fastapi
sudo systemctl enable fastapi     # habilita no boot
journalctl -u fastapi -n 50       # logs
```

---

## 8. CI/CD — GitHub Actions

Arquivo: `.github/workflows/workflow.yml`. Roda em push nos branches `BP-*`, `feature/BP-*` e `main`.

**Estágios (na `main`):**
```
TEST ──▶ MIGRATION ──▶ DEPLOY
```
- **TEST**: lint (pylint), testes unitários, e2e, cobertura.
- **MIGRATION**: SSH na EC2 → `git pull` → roda `run_migrations.py update` (as migrations precisam rodar **na EC2** porque o RDS é privado — o runner do GitHub não alcança).
- **DEPLOY** (`needs: MIGRATION`): SSH na EC2 → `git pull` → instala deps → `systemctl restart fastapi`.
  O último passo instala, no crontab do `ubuntu`, o job que baixa o catálogo de cartas dos sete jogos
  (`src/jobs/sync_card_catalogs.py`, uma vez por dia às 04:17, log em `logs/catalog.log`; o job só
  trabalha num jogo se a última carga de algum idioma dele tem 15 dias ou mais). A linha é marcada com
  `# battlezone-pokemon-catalog` (a marca do tempo em que o job era só do Pokémon, mantida de propósito: é
  por ela que a linha antiga sai) e reinstalada a cada deploy sem duplicar. Como rodar à mão: [README](../README.md).
  Logo depois, outra linha, a cada minuto (`src/jobs/advance_waitlists.py`, log em `logs/waitlists.log`,
  marca `# battlezone-advance-waitlists`), entrega a vaga que abriu ao primeiro da fila de espera e vence a
  oferta de 30 minutos; também reinstalada a cada deploy sem duplicar e sem tocar a do catálogo.

Fail-safe: se o MIGRATION falhar, o DEPLOY não roda (a API não reinicia com schema quebrado).

**Secrets necessários** (Settings → Secrets and variables → Actions):
| Secret | Conteúdo |
|---|---|
| `EC2_HOST` | IP público atual da EC2 |
| `EC2_USERNAME` | `ubuntu` |
| `EC2_SSH_KEY` | chave privada (PEM) autorizada na EC2 |
| `DB_HOST` | `battlezonedb.cilggakky3v2.us-east-1.rds.amazonaws.com` |
| `DB_PORT` | `5432` |
| `DB_NAME` | `battlezonedb` |
| `DB_USER` | `postgres_admin` |
| `DB_PASSWORD` | senha master do RDS |

> Chave de deploy: gerada na EC2 com `ssh-keygen -t rsa -b 4096 -m PEM -f ~/deploy_key -N ""`, adicionando `deploy_key.pub` ao `~/.ssh/authorized_keys`; a privada (`deploy_key`) vai no secret `EC2_SSH_KEY`.

---

### Variáveis do pagamento (BP-53)

O gateway passou a ser o Mercado Pago. No ambiente da API (o `.env` lido pelo serviço `fastapi`
na EC2), troque `ABACATE_PAY_KEY` por `MERCADO_PAGO_ACCESS_TOKEN` e `MERCADO_PAGO_WEBHOOK_SECRET`.
O webhook a cadastrar no painel do Mercado Pago é `https://<domínio da API>/webhooks/mercadopago`,
evento **Pagamentos**. Detalhes em [organizador-e-empresa.md](organizador-e-empresa.md#33-pagamento-do-plano).

O webhook só funciona com a API acessível pela internet: sem Elastic IP e sem HTTPS (seção 9), a
URL cadastrada quebra a cada troca de IP.

### Variáveis da conta Mercado Pago da loja (BP-55)

Cada loja conecta a própria conta por OAuth. O ambiente da API precisa de:

| Variável | Uso |
|---|---|
| `MERCADO_PAGO_CLIENT_ID` | credencial de produção do app no Mercado Pago |
| `MERCADO_PAGO_CLIENT_SECRET` | credencial de produção do app no Mercado Pago |
| `MERCADO_PAGO_ACCESS_TOKEN` | token da conta da plataforma (credenciais de produção do app), usado nas assinaturas de plano |
| `MERCADO_PAGO_WEBHOOK_SECRET` | segredo da assinatura do webhook |
| `MERCADO_PAGO_OAUTH_REDIRECT_URL` | `https://<domínio da API>/mercadopago/oauth/callback`. Cadastre a mesma URL como Redirect URL do app |
| `MERCADO_PAGO_NOTIFICATION_URL` | `https://<domínio da API>/webhooks/mercadopago`. Obrigatória: sem ela a notificação da loja chega sem `company_id` |
| `MERCADO_PAGO_TOKEN_KEY` | chave Fernet que cifra os tokens das lojas |
| `APP_LINK` | URL do front, destino dos redirects do OAuth e do checkout |

Gere a `MERCADO_PAGO_TOKEN_KEY` uma vez por ambiente e guarde um backup. Perder ou trocar a chave
obriga todas as lojas a conectar de novo:
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Sandbox: o app precisa ser de um usuário de teste do tipo Marketplace, com um vendedor e um
comprador de teste. Misturar conta real com contas de teste falha com o código 2034. O estorno
pela API com o token de uma loja de teste falhou com "Unauthorized use of live credentials"
(código 7); o estorno precisa ser validado em produção.

### Variáveis do login social (BP-63)

Configure no ambiente da API as credenciais dos provedores que deseja habilitar:

| Variável | Uso |
|---|---|
| `GOOGLE_CLIENT_ID` | ID do cliente OAuth no Google Cloud Console |
| `GOOGLE_CLIENT_SECRET` | segredo do cliente OAuth do Google; nunca exposto no front |
| `DISCORD_CLIENT_ID` | ID do aplicativo no Discord Developer Portal |
| `DISCORD_CLIENT_SECRET` | segredo OAuth do aplicativo Discord; nunca exposto no front |
| `API_PUBLIC_URL` | URL pública da API, usada nos retornos; padrão `https://api.battlezone.net.br` |

Cadastre nos provedores os endereços de retorno `{API_PUBLIC_URL}/auth/google/callback` e
`{API_PUBLIC_URL}/auth/discord/callback`, substituindo `{API_PUBLIC_URL}` pela URL do ambiente.
Para desenvolvimento, por exemplo, `http://127.0.0.1:9560/auth/google/callback` e
`http://127.0.0.1:9560/auth/discord/callback`. O destino final no front continua sendo `APP_LINK`.
Um provedor só é habilitado quando seu ID e seu segredo estão preenchidos; sem um deles, seu
botão não aparece. O `JWT_SECRET_KEY` assina também o state OAuth de 10 minutos.

### Logs e credenciais temporárias do login social

O retorno ao front usa `/entrar/social#code=...` ou `/completar-cadastro#ticket=...`.
Fragmentos não são enviados por HTTP. A leitura do perfil usa
`POST /auth/social/signup/info` com o ticket no corpo; a antiga consulta GET não existe.
O front remove o fragmento com `replace` antes de chamar a API.

O callback do **provedor** ainda recebe `code` e `state` na query. Ao importar `main:app`,
a API instala um filtro em `uvicorn.access` que remove a query antes de qualquer handler.
O filtro preserva método, caminho, protocolo e status, sem mudar a requisição.
Não habilite captura de corpos, cookies, Authorization ou cabeçalhos de resposta
(Location/Set-Cookie) nessas rotas; eles também podem conter credenciais.

**Antes de habilitar os provedores em produção**, aplique e confira a configuração da
seção 6 nos vhosts HTTP/HTTPS da API e em qualquer proxy, CDN ou gateway à frente dela.
O access log usa apenas `$uri`, sem query nem Referer. O error log padrão do Nginx pode
repetir a URL completa em falhas de upstream: o exemplo suprime somente `/auth/`, mantendo
os demais diagnósticos. Se precisar desses registros, use redação de query no ingress
antes de persistir; não habilite debug que capture a requisição bruta. Confira também erros
ocorridos antes de o Nginx selecionar a location (por exemplo, rejeição de uma requisição
malformada). A configuração do proxy **não** é aplicada automaticamente pelo deploy da API.

Confira com canários sem valor real de credencial: um callback com `code=bp63-code-canary`
e `state=bp63-state-canary`, a consulta POST com `ticket=bp63-ticket-canary` e uma falha de
upstream não podem gravar esses valores nos logs da API/proxy/gateway. Não use credenciais
reais nessa conferência. Testes locais do filtro não comprovam a configuração efetiva da EC2.

---

## 9. Domínio & HTTPS

- Domínio: **`battlezone.net.br`**, registrado no registro.br e com o DNS na Cloudflare.
- Desde a BP-79 (11/11/2026):
  - **Front:** `https://battlezone.net.br` fica na Vercel, e o `www` redireciona para ele. Só esses dois endereços estão no CORS.
  - **API:** `https://api.battlezone.net.br`, por um CNAME proxied para o túnel da Cloudflare.
- O túnel é o `cloudflared` da EC2, em `/etc/cloudflared/config.yml`. Cada host tem uma entrada no `ingress`:
  - `api.battlezone.net.br` vai para `https://localhost:443`, com `originServerName: battlezone.net.br`, o nome do certificado.
  - `ssh.battlezone.net.br` vai para `ssh://localhost:22`, e é por ele que a pipeline faz o deploy.
- O nginx tem `api.battlezone.net.br` no `server_name`.
- Antes de reiniciar o túnel, valide com `sudo cloudflared tunnel --config <arquivo> ingress validate`. O SSH também passa por ele.
- **HTTPS (certbot)** ativo no nginx da EC2 para `battlezone.net.br`. Comandos usados:
  ```bash
  sudo apt install -y certbot python3-certbot-nginx
  sudo certbot --nginx -d battlezone.net.br -d www.battlezone.net.br
  ```
- ⚠️ Como o IP muda sem Elastic IP, o domínio + HTTPS só ficam estáveis após fixar o IP (Elastic IP).

---

## 10. Segurança

- **Nunca** commitar credenciais. Senha do banco só via env var / GitHub Secrets. O `liquibase.generated.properties` (gerado em runtime, contém credenciais) está no `.gitignore`.
- Se uma credencial vazar (ex.: for pro Git), **rotacionar** no RDS (Modify → New master password) — apagar do código não basta.
- Fechar as portas **8000** e **5432** no Security Group; restringir a **22** ao seu IP.

---

## 11. Troubleshooting

| Sintoma | Causa provável | Correção |
|---|---|---|
| `Name or service not known` (host do RDS) | endpoint mudou (rename) ou RDS parado | conferir endpoint no console (Connectivity & security) e status `Available` |
| Liquibase: `connection could not be created` | `DB_HOST` errado (host/porta) | usar `battlezonedb...:5432`; se auth falhar seria outra msg |
| `password authentication failed` | senha errada | conferir `DB_PASSWORD` |
| `database ... does not exist` | `DB_NAME` errado | usar `battlezonedb` |
| Site por IP dá timeout | IP mudou (sem Elastic IP) ou porta 80 fechada | pegar IP atual no console; liberar porta 80 no SG |
| Pipeline: `missing server host` | secret `EC2_HOST` vazio | cadastrar/atualizar o secret |
| Pipeline: `ssh: no key found` / auth fail | `EC2_SSH_KEY` inválido (formato `.ppk`, vazio, chave errada) | usar chave PEM autorizada na EC2 |
| PuTTY: `Server refused our key` | usuário errado (`ubuntu`, não o nome da chave) ou chave errada | usuário `ubuntu`; ou usar EC2 Instance Connect |
| DBeaver: `Unknown host ubuntu` | `ubuntu` colocado no campo Host em vez de User Name | Host = IP da EC2; User Name = `ubuntu` |

---

*Gerado a partir da configuração feita em sessão de setup (ago/2026).*

## 10. Homologação (BP-81)

- **API:** `https://api-homolog.battlezone.net.br`. É uma segunda cópia na mesma EC2:
  - pasta `/home/ubuntu/projeto/battlezone-api-homolog`;
  - serviço `fastapi-homolog`, em `127.0.0.1:8001`;
  - `.env` próprio na pasta;
  - entrada própria no `ingress` do túnel, direto para `http://localhost:8001`.
- **Banco:** database `battlezone_homolog` no mesmo RDS, nunca o `battlezonedb`.
- **Front:** `https://battlezone-bay.vercel.app`, que publica a branch `homolog` do front. No `.env` da homologação, `CORS_ORIGINS` aceita só esse endereço.
- **Deploy:** push na branch `homolog` deste repositório roda o job `HOMOLOG`:
  1. atualiza a pasta;
  2. roda as migrations no `battlezone_homolog`;
  3. reinicia o `fastapi-homolog`;
  4. confere o `openapi.json`.
- **Ambiente Python:** a homologação usa o `venv` da produção, porque o disco de 8 GB não comporta outro. Se a branch `homolog` ganhar uma dependência nova, instale à parte.
- **Segredos próprios:** o `.env` da homologação tem `JWT_SECRET_KEY` e `MERCADO_PAGO_TOKEN_KEY` próprios. O Mercado Pago fica vazio até haver credenciais de **teste**: a homologação nunca move dinheiro real.

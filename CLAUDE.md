# BattleZone API — padrões de código

Repositório canônico: `Greffx/battlezone-api` (branch `main`). O `origin` local é o fork
`MatheusGiovani633/battlezone-api` e pode estar atrasado. Antes de analisar ou seguir padrões,
compare com a `main` do Greffx.

Stack: Python 3.13, FastAPI, Pydantic v2, psycopg2 com SQL puro (sem ORM), Liquibase (XML), pytest.
Rodar a partir da raiz com `pipenv run <script>` (`lint`, `test-unit`, `local-start`, `migrate`).

## Idioma

- Código, identificadores, docstrings, comentários, logs e **mensagens de erro para o cliente**: inglês.
- Banco (tabelas e colunas): inglês, snake_case.
- `docs/*.md` e mensagens de commit: português.
- Commits: `BP-<n> <descrição>`. Branches: `BP-<n>`, que é o padrão que dispara a pipeline.

## Camadas e arquivos

O fluxo é `controller → service → repository → queries`. A camada `api/` é a única que conhece
HTTP/FastAPI.

| Pasta | Arquivo | Conteúdo |
|---|---|---|
| `api/controllers/` | `<recurso>_controller.py` | `APIRouter(prefix="/<recursos>", tags=[...])` |
| `api/webhooks/` | `<provedor>_webhooks.py` | routers que recebem callbacks externos |
| `api/validation/` | `user_auth.py`, `organizer_auth.py` | guards: `get_current_user` (logado) e `get_current_organizer` (logado e organizador) |
| `api/schemas/` | `<recurso>_request_schemas.py` e `<recurso>_response_schemas.py` | sempre em arquivos separados |
| `api/mappers/` | `<recurso>_mapper.py` | funções de módulo `to_response(...)` e `to_<dominio>(...)` |
| `application/domain/models/` | `<entidade>.py` | `pydantic.BaseModel` |
| `application/domain/enums/` | `<nome>.py` | `StrEnum` |
| `application/services/` | `<plural>_service.py` | classe `<Plural>Service` |
| `infrastructure/repositories/` | `<plural>_repository.py` | classe `<Plural>Repository` |
| `infrastructure/db/queries/` | `<entidade>_queries.py` | constantes SQL |
| `infrastructure/clients/` | `<provedor>_client.py` | clientes HTTP externos |
| `utils/config.py` | — | `ApiConfig`, um `@classmethod` por variável de ambiente |
| `utils/exceptions/common_exceptions.py` | — | exceções |

Todo módulo começa com a docstring:
```python
"""
@module: <nome>
"""
```

Use docstrings no estilo Google (`Args:`, `Returns:`, `Raises:`) em toda função e classe pública.
Escreva "logged-in" com hífen. Linhas com no máximo 100 caracteres (pylint).

## Controller

- Autenticação: `user: User = Depends(get_current_user)`, importado de `api.validation.user_auth`.
  Sem token, ou com token inválido ou vencido, a resposta é 401.
- Rotas só de organizador: use o guard `get_current_organizer` (`api.validation.organizer_auth`).
  Ele responde 401 sem login e 403 para quem não tem perfil de organizador.
  - Declare-o no router (`dependencies=[Depends(get_current_organizer)]`), para que rotas novas já nasçam protegidas.
  - Receba-o também como parâmetro (`organizer: Organizer = Depends(get_current_organizer)`). O FastAPI resolve uma vez só por request.
  - O service recebe o `Organizer` pronto e não chama `require_profile` de novo. Exemplo: `organizer_tournament_controller.py`.
- Instancie o service dentro do handler (`service = XService()`) e chame com argumentos nomeados.
- Converta para a resposta com o mapper (`x_mapper.to_response(...)`). Não monte DTOs no controller.
- Declare `status_code=HTTPStatus.X` (`CREATED` no POST) e `response_model=`.
- DELETE devolve `Response(status_code=HTTPStatus.NO_CONTENT)` e não apaga: desativa (`active = false`).
- Registre o router em `src/main.py` com `app.include_router(...)`.

## Schemas (DTOs)

- Herdam `ApiModel` (`api/schemas/common_schemas.py`), que expõe camelCase no JSON e aceita snake_case.
- Valide com `Field(min_length=..., gt=0)`. Normalize com `@field_validator`, por exemplo CNPJ e CEP só com dígitos e UF em maiúscula.
- Em updates, todos os campos são `Optional[...] = None`.

## Domain models

- `pydantic.BaseModel` com `id: Optional[int] = None`.
- **Sem `from_dict`.** Construa com `Model.model_validate(row)` ou `Model(**data)`.
- Relações são objetos aninhados (`subscription.organizer`, `subscription.plan`), não só ids.
- Regras de estado da própria entidade ficam como métodos do model (`Subscription.can_use_platform()`).
- Valores monetários são inteiros em centavos (`price: int`).

## Service

```python
class XService:
    """X service class"""

    def __init__(self, repo: Optional[XRepository] = None, other_service: Optional[OtherService] = None):
        self._repo = repo or XRepository()
        self._other_service = other_service or OtherService()
```

- As dependências entram pelo construtor com default, o que permite trocá-las por mocks nos testes.
- Parâmetros opcionais são keyword-only (`*`).
- Regras de negócio e erros ficam aqui. Lance subclasses de `BaseApiException`.
- Use o par `get_x` / `require_x`: `get_x` devolve `Optional`, e `require_x` devolve a entidade ou lança a exceção.
- Recursos de outro dono devolvem `NotFoundException` (404), não 403, para não revelar que existem.
- Logue com `logger = logging.getLogger(__name__)` e `logger.info("...")` antes de escrever no banco.

## Repository

```python
class XRepository:
    """X repository class"""

    def __init__(self, connection: Optional[DbUtils] = None):
        self._conn = connection or DbUtils.connect()
```

- Todo método usa `try:` + `with self._conn.cursor() as cur:`. O cursor é `RealDictCursor`, então a linha vem como `dict`.
- Escrita: `execute(INSERT ... RETURNING id)`, depois `execute(GET_X_BY_ID)`, `commit()` e retorna o model relido.
- Leitura: `return X.model_validate(row) if row else None`.
- Com join: monte o model num `@staticmethod _build_x(row)` a partir de colunas com alias (`p.name AS plan_name`).
- No `except Exception as exc:` faça `rollback()` (só em escrita), logue e lance `raise RepositoryException(f"Error while <ação>: {exc}") from exc`.
- Operações em várias tabelas ficam no mesmo cursor, com um único `commit`.

## Queries

- Constantes `UPPER_SNAKE_CASE` em `<entidade>_queries.py`: `CREATE_X`, `GET_X_BY_ID`, `GET_X_BY_<CAMPO>`, `UPDATE_X`, `LIST_X_BY_<CAMPO>`.
- Sempre parâmetros nomeados `%(nome)s` com dict. Nunca tupla posicional e nunca f-string.
- Uma coluna por linha. Os INSERT terminam com `RETURNING id`.

## Exceções

Erro novo de API é uma subclasse de `BaseApiException` com o status fixo:

```python
class XException(BaseApiException):
    """
    XException class
    """

    def __init__(
        self,
        error_message: str,
    ):
        super().__init__(error_message, HTTPStatus.CONFLICT)
```

O handler em `main.py` converte para o envelope `{"resultData": {"code", "description", "responseId"}}`.

## Clientes externos

- A configuração vem de `ApiConfig` (nunca `os.getenv` espalhado pelo código). Segredos ficam só em variável de ambiente.
- `requests` com `timeout=` e `response.raise_for_status()`.

## Migrations (Liquibase)

- Arquivo `changelogs/NNN-create-<entidade>.xml`, incluído em `db.changelog-master.xml`.
- `changeSet id="NNN-<acao>-<entidade>"`, com numeração global sequencial entre os arquivos (o último é `014`), e `author` preenchido.
- Tabelas no singular (exceção: `users`). FK `<entidade>_id`.
- Nomes de constraint: `fk_<tabela>_<ref>`, `uq_<tabela>_<coluna>`, `idx_<tabela>_<coluna>`.
- Todo changeSet tem um bloco `<rollback>`.
- **Nunca edite um changeSet que já foi aplicado.** Crie um novo.

## Testes

- `unittest.TestCase`, rodado pelo pytest. Arquivos em `tests/unit/{controllers,services,repositories}/test_<nome>.py`.
- Fixtures em `tests/fixtures/*.json`. Cada chave de topo vira atributo da classe via `@pytest.mark.usefixtures("user", "plan", ...)` e é acessada como `self.user`.
- Objeto testado em `self.sut`. Nomes `test_<metodo>_<cenario>`, com docstring em cada teste.
- **Service**: injete `MagicMock()` pelo construtor.
- **Repository**: `conn = MagicMock()` e `conn.cursor.return_value.__enter__.return_value = cursor`. Verifique `commit` e `rollback`.
- **Controller**: `TestClient(app)` e `app.dependency_overrides[get_current_user] = lambda: user`. Troque o service com `@patch("api.controllers.x_controller.XService")` e limpe os overrides no `tearDown`.
- Cubra o caminho feliz e cada exceção, conferindo o status HTTP no controller.

## Não copie (inconsistências no código atual)

- Atribuir direto ao módulo em teste (`subscriptions_controller.SubscriptionsService = lambda: ...`): isso vaza entre testes. Use `@patch`.
- Service que devolve `dict` em vez de model tipado (`create_subscription`).
- Checagens mortas depois de `get_available`, que já lança a exceção.
- "subscriptions.json" em docstrings, que sobrou de um replace.
- Usar `SecurityService.decode_token` fora da confirmação de email sem tratar a exceção. Ele lança `InvalidEmailException` (400), que é o certo na confirmação, mas em autenticação o erro tem que virar `UnauthorizedException` (401), como o `get_current_user` faz.

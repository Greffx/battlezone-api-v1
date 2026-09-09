"""Executa as migrations do banco via Liquibase (pyliquibase).

Uso:
    python run_migrations.py [comando] [args...]

Comandos:
    update        aplica os changesets pendentes (padrao)
    status        lista os changesets pendentes
    validate      valida a integridade do changelog
    updateSQL     imprime o SQL que seria executado (dry-run)
    rollback TAG  desfaz ate a tag informada
    release-locks libera o lock do DATABASECHANGELOGLOCK

Conexao: lida das variaveis de ambiente (com fallback para localhost/dev):
    DB_HOST (localhost)  DB_PORT (5432)  DB_NAME (battlezonedb)
    DB_USER (postgres)   DB_PASSWORD (obrigatoria, sem default)
"""
import os
import sys

from pyliquibase import Pyliquibase

# Quando executado como script (ex.: `python src/.../run_migrations.py` a partir da raiz, ou
# `python run_migrations.py` dentro da pasta), o diretorio `src` pode nao estar no sys.path.
# Sobe 3 niveis (migrations -> db -> infrastructure -> src)
# e o adiciona para permitir `from utils...`.
_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from utils.config import ApiConfig  # pylint: disable=wrong-import-position

MIGRATIONS_DIR = os.path.dirname(os.path.abspath(__file__))
GENERATED_PROPERTIES = os.path.join(MIGRATIONS_DIR, "liquibase.generated.properties")


def _build_properties() -> str:
    """Gera um liquibase.properties efetivo a partir do ambiente e retorna o caminho."""

    if not ApiConfig.db_password():
        raise SystemExit(
            "DB_PASSWORD nao definida. Defina a variavel de ambiente antes de rodar as migrations "
            "(ex.: export DB_PASSWORD=...). Nunca coloque a senha no codigo."
        )

    url = f"jdbc:postgresql://{ApiConfig.db_host()}:{ApiConfig.db_port()}/{ApiConfig.db_name()}"

    # Em arquivos .properties do Java a barra invertida e caractere de escape,
    # entao no Windows o caminho absoluto precisa usar barras normais.
    search_path = MIGRATIONS_DIR.replace("\\", "/")
    content = "\n".join(
        [
            f"searchPath={search_path}",
            "changeLogFile=db.changelog-master.xml",
            f"url={url}",
            f"username={ApiConfig.db_user()}",
            f"password={ApiConfig.db_password()}",
            "driver=org.postgresql.Driver",
            "",
        ]
    )

    with open(GENERATED_PROPERTIES, "w", encoding="utf-8") as handle:
        handle.write(content)

    return GENERATED_PROPERTIES


def main() -> None:
    """Le o comando dos argumentos e executa a operacao correspondente no Liquibase."""
    command = sys.argv[1] if len(sys.argv) > 1 else "update"
    extra = sys.argv[2:]

    liquibase = Pyliquibase(defaultsFile=_build_properties())

    if command == "update":
        liquibase.update()
    elif command == "status":
        liquibase.status()
    elif command == "validate":
        liquibase.validate()
    elif command == "updateSQL":
        liquibase.updateSQL()
    elif command == "rollback":
        if not extra:
            raise SystemExit("rollback requer uma TAG: python run_migrations.py rollback <tag>")
        liquibase.rollback(extra[0])
    elif command == "release-locks":
        liquibase.release_locks()
    else:
        # repassa qualquer outro comando direto para o liquibase
        liquibase.execute(command, *extra)


if __name__ == "__main__":
    main()

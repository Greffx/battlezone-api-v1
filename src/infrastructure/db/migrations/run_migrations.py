import os
import sys
import logging
from pyliquibase import Pyliquibase

# Configuração básica do logger
logging.basicConfig(
    level=logging.DEBUG,  # pode ser INFO, WARNING, ERROR
    format="%(asctime)s - %(levelname)s - %(message)s",
)

logger = logging.getLogger(__name__)

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from utils.config import ApiConfig  # pylint: disable=wrong-import-position

MIGRATIONS_DIR = os.path.dirname(os.path.abspath(__file__))
GENERATED_PROPERTIES = os.path.join(MIGRATIONS_DIR, "liquibase.generated.properties")


def _build_properties() -> str:
    """Gera um liquibase.properties efetivo a partir do ambiente e retorna o caminho."""

    if not ApiConfig.db_password():
        logger.error("DB_PASSWORD não definida no ambiente")
        raise SystemExit(
            "DB_PASSWORD nao definida. Defina a variavel de ambiente antes de rodar as migrations "
            "(ex.: export DB_PASSWORD=...). Nunca coloque a senha no codigo."
        )

    url = f"jdbc:postgresql://{ApiConfig.db_host()}:{ApiConfig.db_port()}/{ApiConfig.db_name()}"
    logger.debug(f"Montando URL JDBC: {url}")

    search_path = MIGRATIONS_DIR.replace("\\", "/")
    content = "\n".join(
        [
            f"searchPath={search_path}",
            "changeLogFile=db.changelog-master.xml",
            f"url={url}",
            f"username={ApiConfig.db_user()}",
            f"password={ApiConfig.db_password()}",
            "driver=org.postgresql.Driver",
            "logLevel=DEBUG",  # força Liquibase a detalhar mais
            "",
        ]
    )

    with open(GENERATED_PROPERTIES, "w", encoding="utf-8") as handle:
        handle.write(content)

    logger.info(f"Arquivo de propriedades gerado em {GENERATED_PROPERTIES}")
    return GENERATED_PROPERTIES


def main() -> None:
    """Le o comando dos argumentos e executa a operacao correspondente no Liquibase."""
    command = sys.argv[1] if len(sys.argv) > 1 else "update"
    extra = sys.argv[2:]

    logger.info("=== Liquibase connection debug ===")
    logger.info(f"DB_HOST={ApiConfig.db_host()}")
    logger.info(f"DB_PORT={ApiConfig.db_port()}")
    logger.info(f"DB_NAME={ApiConfig.db_name()}")
    logger.info(f"DB_USER={ApiConfig.db_user()}")
    logger.info(f"DB_PASSWORD={'***' if ApiConfig.db_password() else None}")
    logger.info("==================================")

    try:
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
                logger.error("Rollback sem TAG informada")
                raise SystemExit("rollback requer uma TAG: python run_migrations.py rollback <tag>")
            liquibase.rollback(extra[0])
        elif command == "release-locks":
            liquibase.release_locks()
        else:
            liquibase.execute(command, *extra)

    except Exception as e:
        logger.exception("Erro durante execução do Liquibase")
        raise


if __name__ == "__main__":
    main()

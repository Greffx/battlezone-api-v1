"""Script para executar migrations do banco via Liquibase (pyliquibase)."""

import logging
import os
import sys
import tempfile
from pyliquibase import Pyliquibase

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from utils.config import ApiConfig  # pylint: disable=wrong-import-position

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

MIGRATIONS_DIR = os.path.dirname(os.path.abspath(__file__))


def _build_properties() -> str:
    """Gera o liquibase.properties efetivo em diretorio temporario e retorna o caminho."""
    if not ApiConfig.db_password():
        logger.error("DB_PASSWORD não definida no ambiente")
        raise SystemExit(
            "DB_PASSWORD nao definida. Defina a variavel de ambiente antes de rodar as migrations "
            "(ex.: export DB_PASSWORD=...). Nunca coloque a senha no codigo."
        )

    url = f"jdbc:postgresql://{ApiConfig.db_host()}:{ApiConfig.db_port()}/{ApiConfig.db_name()}"
    logger.debug("Montando URL JDBC: %s", url)

    search_path = MIGRATIONS_DIR.replace("\\", "/")
    content = "\n".join(
        [
            f"searchPath={search_path}",
            "changeLogFile=db.changelog-master.xml",
            f"url={url}",
            f"username={ApiConfig.db_user()}",
            f"password={ApiConfig.db_password()}",
            "driver=org.postgresql.Driver",
            "logLevel=DEBUG",
            "",
        ]
    )

    # Cria arquivo temporario no /tmp onde nao ha restricao de escrita
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        suffix=".properties",
        prefix="liquibase.generated.",
        delete=False,
    ) as handle:
        handle.write(content)
        generated_properties = handle.name

    logger.info("Arquivo de propriedades gerado em %s", generated_properties)
    return generated_properties


def main() -> None:
    """Le o comando dos argumentos e executa a operacao correspondente no Liquibase."""
    command = sys.argv[1] if len(sys.argv) > 1 else "update"
    extra = sys.argv[2:]

    logger.info("=== Liquibase connection debug ===")
    logger.info("DB_HOST=%s", ApiConfig.db_host())
    logger.info("DB_PORT=%s", ApiConfig.db_port())
    logger.info("DB_NAME=%s", ApiConfig.db_name())
    logger.info("DB_USER=%s", ApiConfig.db_user())
    logger.info("DB_PASSWORD=%s", "***" if ApiConfig.db_password() else None)
    logger.info("==================================")

    properties_file = None
    try:
        properties_file = _build_properties()
        liquibase = Pyliquibase(defaultsFile=properties_file)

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

    except Exception:  # pylint: disable=broad-exception-caught
        logger.exception("Erro durante execução do Liquibase")
        raise
    finally:
        # Remove o arquivo temporario contendo a senha
        if properties_file and os.path.exists(properties_file):
            try:
                os.remove(properties_file)
                logger.debug("Arquivo temporario %s removido.", properties_file)
            except OSError:
                pass


if __name__ == "__main__":
    main()

"""Script para preencher latitude e longitude dos enderecos ja cadastrados.

Rodar a mao, nunca na subida da API:

    python src/infrastructure/db/migrations/backfill_address_coordinates.py [intervalo] [--all]

O endereco completo ja esta guardado em `address`, entao da para geocodificar
rua, numero, cidade e UF no Nominatim e completar as colunas que a migration
013 criou vazias.

Por padrao o script pega so os enderecos sem coordenada. Com `--all` ele
recalcula todos, que e o caminho para corrigir as linhas gravadas pela fonte
antiga, quando a coordenada vinha do CEP e caia no centro do municipio.

O intervalo entre as chamadas e de no minimo 1 segundo, que e o que a politica
de uso do Nominatim pede.
"""

import logging
import os
import sys
import time

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# pylint: disable=wrong-import-position
from application.domain.models.address import Address
from application.services.addresses_service import AddressesService
from infrastructure.db.queries.company_queries import (
    LIST_ADDRESSES,
    LIST_ADDRESSES_WITHOUT_COORDINATES,
    SET_ADDRESS_COORDINATES,
)
from utils.exceptions.common_exceptions import BaseApiException
from utils.sql_db_utils import DbUtils

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

MIN_DELAY_SECONDS = 1.0
RECALCULATE_FLAGS = ("--all", "--recalculate")


def _read_options() -> tuple[float, bool]:
    """Le o intervalo entre chamadas e o modo de recalculo dos argumentos.

    Returns:
        tuple[float, bool]: segundos de espera entre uma consulta e a
            seguinte, nunca abaixo do minimo da politica do Nominatim, e se e
            para recalcular tambem quem ja tem coordenada
    """
    delay_seconds = MIN_DELAY_SECONDS
    recalculate = False

    for argument in sys.argv[1:]:
        if argument in RECALCULATE_FLAGS:
            recalculate = True
            continue

        try:
            delay_seconds = max(MIN_DELAY_SECONDS, float(argument))
        except ValueError:
            raise SystemExit(
                "O intervalo tem que ser um numero de segundos, "
                f"e nao {argument!r}."
            ) from None

    return delay_seconds, recalculate


def _list_targets(connection, recalculate: bool) -> list[dict]:
    """Lista os enderecos que o script vai geocodificar.

    Args:
        connection: conexao aberta com o banco
        recalculate (bool): True para pegar todos, e nao so os sem coordenada
    Returns:
        list[dict]: linhas com `id`, `street`, `city`, `state` e `zip_code`
    """
    query = LIST_ADDRESSES if recalculate else LIST_ADDRESSES_WITHOUT_COORDINATES

    with connection.cursor() as cur:
        cur.execute(query)
        return list(cur.fetchall())


def _save_coordinates(connection, address_id: int, latitude, longitude) -> None:
    """Grava a coordenada de um endereco.

    Args:
        connection: conexao aberta com o banco
        address_id (int): id do endereco
        latitude: latitude devolvida pelo geocodificador
        longitude: longitude devolvida pelo geocodificador
    """
    with connection.cursor() as cur:
        cur.execute(
            SET_ADDRESS_COORDINATES,
            {"id": address_id, "latitude": latitude, "longitude": longitude},
        )
    connection.commit()


def backfill(
    connection,
    service: AddressesService,
    delay_seconds: float,
    recalculate: bool = False,
) -> dict:
    """Geocodifica cada endereco alvo e grava a coordenada que achar.

    Uma falha em um endereco nao derruba o restante: o script segue e o
    endereco continua como estava para a proxima execucao.

    Args:
        connection: conexao aberta com o banco
        service (AddressesService): servico que geocodifica o endereco
        delay_seconds (float): espera entre uma consulta e a seguinte
        recalculate (bool): True para refazer tambem quem ja tem coordenada
    Returns:
        dict: contagem de `pending`, `updated`, `skipped` e `failed`
    """
    targets = _list_targets(connection, recalculate)
    report = {"pending": len(targets), "updated": 0, "skipped": 0, "failed": 0}

    logger.info("Enderecos a geocodificar: %s", report["pending"])

    for index, row in enumerate(targets):
        if index and delay_seconds:
            time.sleep(delay_seconds)

        address = Address(
            id=row["id"],
            street=row["street"],
            city=row["city"],
            state=row["state"],
            zip_code=row["zip_code"],
        )

        try:
            latitude, longitude = service.locate(address=address)
        except BaseApiException as exc:
            report["failed"] += 1
            logger.error("Endereco %s: falha ao geocodificar: %s", row["id"], exc)
            continue

        if latitude is None or longitude is None:
            report["skipped"] += 1
            logger.info("Endereco %s: o geocodificador nao achou o endereco.", row["id"])
            continue

        _save_coordinates(connection, row["id"], latitude, longitude)
        report["updated"] += 1
        logger.info("Endereco %s localizado em %s / %s.", row["id"], latitude, longitude)

    return report


def main() -> None:
    """Executa o preenchimento retroativo e imprime o resumo."""
    delay_seconds, recalculate = _read_options()
    logger.info("Intervalo entre consultas: %ss", delay_seconds)
    logger.info("Recalculando todos: %s", recalculate)

    connection = DbUtils.connect()

    try:
        report = backfill(connection, AddressesService(), delay_seconds, recalculate)
    finally:
        connection.close()

    logger.info(
        "Resumo: %s alvos, %s atualizados, %s nao encontrados, %s com falha.",
        report["pending"],
        report["updated"],
        report["skipped"],
        report["failed"],
    )


if __name__ == "__main__":
    main()

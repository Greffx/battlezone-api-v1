"""
Configuração de logging da aplicação BattleZone API.

Grava apenas erros (ERROR e CRITICAL) em /var/log/battlezone/error.log,
com rotação por tamanho. Horários em America/Sao_Paulo.
"""

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from logging.handlers import RotatingFileHandler
from pathlib import Path

TZ_BR = ZoneInfo("America/Sao_Paulo")

"""
Configuração de timezone para o Brasil.
"""

LOG_DIR = Path("/var/log/battlezone/")
MAX_BYTES = 10 * 1024 * 1024
BACKUP_COUNT = 5
LOG_LEVEL = logging.ERROR
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

def _tz_br(timestamp):
    return datetime.fromtimestamp(timestamp, TZ_BR).timetuple()


def setup_logging() -> None:
    """Configura o logger raiz. Chamar uma única vez, na inicialização."""

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    formatter.converter = _tz_br

    error_handler = RotatingFileHandler(
        LOG_DIR / "error.log",
        maxBytes=MAX_BYTES,
        backupCount=BACKUP_COUNT,
        encoding="utf-8",
    )
    error_handler.setFormatter(formatter)
    error_handler.setLevel(logging.ERROR)

    root = logging.getLogger()
    root.setLevel(logging.ERROR)
    root.handlers.clear()
    root.addHandler(error_handler)

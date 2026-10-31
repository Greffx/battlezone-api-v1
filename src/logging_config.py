"""
Configuração de logging da aplicação BattleZone API.

Grava apenas erros (ERROR e CRITICAL) em <LOG_DIR>/error.log, com rotação por
tamanho. O diretório vem da env var LOG_DIR (padrão: ./logs); em produção,
aponte para /var/log/battlezone. Horários em America/Sao_Paulo.
"""

import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from logging.handlers import RotatingFileHandler
from pathlib import Path

TZ_BR = ZoneInfo("America/Sao_Paulo")

LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))
MAX_BYTES = 10 * 1024 * 1024
BACKUP_COUNT = 5
LOG_LEVEL = logging.ERROR
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class AccessLogQueryFilter(logging.Filter):
    """Keep Uvicorn's method, path and status without logging bearer query values."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact the request target before any access-log handler can format it."""
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, target, version, status = record.args
            record.args = (client, method, target.split("?", 1)[0], version, status)
        return True


def _tz_br(timestamp):
    """Converte o timestamp do log para o fuso de America/Sao_Paulo."""
    return datetime.fromtimestamp(timestamp, TZ_BR).timetuple()


def setup_logging() -> None:
    """Configura o logger raiz. Chamar uma única vez, na inicialização.

    Tenta gravar em arquivo (LOG_DIR/error.log); se o diretório não puder ser
    criado/escrito (ex.: sem permissão no CI ou local), cai para o console em
    vez de derrubar a aplicação.
    """
    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    formatter.converter = _tz_br

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(
            LOG_DIR / "error.log",
            maxBytes=MAX_BYTES,
            backupCount=BACKUP_COUNT,
            encoding="utf-8",
        )
    except OSError:
        handler = logging.StreamHandler()

    handler.setFormatter(formatter)
    handler.setLevel(LOG_LEVEL)

    root = logging.getLogger()
    root.setLevel(LOG_LEVEL)
    root.handlers.clear()
    root.addHandler(handler)

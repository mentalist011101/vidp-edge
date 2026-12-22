"""Journaux JSON sur la sortie standard, une ligne par événement (D6, D8)."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from common.timeutil import format_utc

# Attributs standard d'un LogRecord : tout le reste vient de `extra=` et est recopié.
_STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}
# Champ ajouté par uvicorn : le même message avec des codes couleur de terminal.
_DROPPED = {"color_message"}


class JsonFormatter(logging.Formatter):
    """Une ligne JSON : horodatage UTC à la ms, niveau, service, machine, logger, message, extra.

    `host` est la machine qui écrit (edge-a, cloud…), libellé `node` dans Loki (S4-3). Il est
    distinct du champ `node` d'un événement, qui nomme l'Edge d'origine du segment : un journal du
    Cloud sur un segment d'edge-a porte host=cloud et node=edge-a.
    """

    def __init__(self, service: str, host: str | None = None) -> None:
        super().__init__()
        self.service = service
        self.host = host

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": format_utc(datetime.fromtimestamp(record.created, UTC)),
            "level": record.levelname,
            "service": self.service,
            **({"host": self.host} if self.host else {}),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD and key not in _DROPPED and key not in entry:
                entry[key] = value
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def setup_logging(service: str, level: str = "INFO", host: str | None = None) -> None:
    """Remplace la configuration du logger racine : JSON sur stdout seulement."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service, host))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # Les journaux d'uvicorn passent par le logger racine, donc en JSON eux aussi.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True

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
    """Une ligne JSON : horodatage UTC à la ms, niveau, service, logger, message, extra."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": format_utc(datetime.fromtimestamp(record.created, UTC)),
            "level": record.levelname,
            "service": self.service,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD and key not in _DROPPED and key not in entry:
                entry[key] = value
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def setup_logging(service: str, level: str = "INFO") -> None:
    """Remplace la configuration du logger racine : JSON sur stdout seulement."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    # Les journaux d'uvicorn passent par le logger racine, donc en JSON eux aussi.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True

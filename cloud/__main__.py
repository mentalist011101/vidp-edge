"""Lance le service Cloud : python -m cloud."""

from __future__ import annotations

import logging

import uvicorn

from cloud.app import create_app
from cloud.db import migrer_avec_attente
from cloud.settings import CloudSettings
from common.logs import setup_logging


def main() -> None:
    settings = CloudSettings()
    setup_logging("cloud", settings.log_level, "cloud")
    logging.getLogger("cloud").info(
        "démarrage", extra={"database_configured": settings.database_url is not None}
    )
    if settings.database_url and settings.migrate_on_start:
        # Échec après le délai : le processus s'arrête et l'orchestrateur le relance.
        migrer_avec_attente(settings.database_url)
    uvicorn.run(
        create_app(settings), host=settings.http_host, port=settings.http_port, log_config=None
    )


if __name__ == "__main__":
    main()

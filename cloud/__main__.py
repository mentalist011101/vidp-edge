"""Lance le service Cloud : python -m cloud."""

from __future__ import annotations

import logging

import uvicorn

from cloud.app import create_app
from cloud.settings import CloudSettings
from common.logs import setup_logging


def main() -> None:
    settings = CloudSettings()
    setup_logging("cloud", settings.log_level)
    logging.getLogger("cloud").info(
        "démarrage", extra={"database_configured": settings.database_url is not None}
    )
    uvicorn.run(
        create_app(settings), host=settings.http_host, port=settings.http_port, log_config=None
    )


if __name__ == "__main__":
    main()

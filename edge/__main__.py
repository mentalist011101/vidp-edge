"""Lance le service Edge : python -m edge (API de santé et blocs du pipeline)."""

from __future__ import annotations

import logging
import threading

import uvicorn

from common.logs import setup_logging
from edge import blocs
from edge.app import create_app
from edge.settings import EdgeSettings


def main() -> None:
    settings = EdgeSettings()
    setup_logging("edge", settings.log_level, settings.node_id)
    logging.getLogger("edge").info(
        "démarrage", extra={"node": settings.node_id, "buffer_dir": str(settings.buffer_dir)}
    )
    # Découpeur (et plus tard transcripteur, envoyeur) dans ce même conteneur, à côté de l'API.
    arret = threading.Event()
    fils = blocs.demarrer(settings, arret)
    try:
        uvicorn.run(
            create_app(settings), host=settings.http_host, port=settings.http_port, log_config=None
        )
    finally:
        arret.set()  # SIGTERM : uvicorn rend la main, puis ffmpeg finit son segment et s'arrête
        for fil in fils:
            fil.join(timeout=15)


if __name__ == "__main__":
    main()

"""Lance le service Edge : python -m edge."""

from __future__ import annotations

import logging

import uvicorn

from common.logs import setup_logging
from edge.app import create_app
from edge.settings import EdgeSettings


def main() -> None:
    settings = EdgeSettings()
    setup_logging("edge", settings.log_level)
    logging.getLogger("edge").info(
        "démarrage", extra={"node": settings.node_id, "buffer_dir": str(settings.buffer_dir)}
    )
    uvicorn.run(
        create_app(settings), host=settings.http_host, port=settings.http_port, log_config=None
    )


if __name__ == "__main__":
    main()

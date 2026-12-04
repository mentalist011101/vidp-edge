"""Application HTTP de l'Edge : pour l'instant, seulement les points de santé."""

from __future__ import annotations

import os

from fastapi import FastAPI

from common.health import Readiness, health_router
from edge.settings import EdgeSettings


def buffer_ready(settings: EdgeSettings) -> Readiness:
    """Prêt si le dossier du buffer existe et est accessible en écriture."""
    path = settings.buffer_dir
    if not path.is_dir():
        return Readiness(False, f"dossier du buffer absent : {path}")
    if not os.access(path, os.W_OK):
        return Readiness(False, f"dossier du buffer non accessible en écriture : {path}")
    return Readiness(True, "buffer accessible")


def create_app(settings: EdgeSettings) -> FastAPI:
    app = FastAPI(title="VidP-Edge — Edge", docs_url=None, redoc_url=None)
    app.include_router(health_router(lambda: buffer_ready(settings)))
    return app

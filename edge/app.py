"""Application HTTP de l'Edge : points de santé et métriques (/metrics)."""

from __future__ import annotations

import os

from fastapi import FastAPI, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from common.health import Readiness, health_router
from edge import metriques  # noqa: F401  (déclare les métriques : /metrics complet dès le démarrage)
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

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        """Métriques au format texte de Prometheus (S4-1, edge/metriques.py)."""
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
    return app

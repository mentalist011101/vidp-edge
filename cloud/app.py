"""Application HTTP du Cloud : pour l'instant, seulement les points de santé."""

from __future__ import annotations

from fastapi import FastAPI

from cloud.settings import CloudSettings
from common.health import Readiness, health_router


def database_ready(settings: CloudSettings) -> Readiness:
    """Prêt si PostgreSQL répond à SELECT 1 dans le délai fixé."""
    if not settings.database_url:
        return Readiness(False, "CLOUD_DATABASE_URL non définie")
    import psycopg  # dépendance du groupe « cloud » seulement

    try:
        with psycopg.connect(settings.database_url, connect_timeout=settings.db_timeout_s) as conn:
            conn.execute("SELECT 1")
    except psycopg.Error as exc:
        return Readiness(False, f"base injoignable : {type(exc).__name__}")
    return Readiness(True, "base joignable")


def create_app(settings: CloudSettings) -> FastAPI:
    app = FastAPI(title="VidP-Edge — Cloud", docs_url=None, redoc_url=None)
    app.include_router(health_router(lambda: database_ready(settings)))
    return app

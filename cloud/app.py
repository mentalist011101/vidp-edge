"""Application HTTP du Cloud : santé, réception (F4), lecture (F5) et fichiers HLS (F6)."""

from __future__ import annotations

import mimetypes
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import REGISTRY

from cloud.db import ouvrir_reserve
from cloud.export import export_router
from cloud.lecture import lecture_router
from cloud.metriques import (
    CollecteurTravaux,
    metriques_router,
    observer_reception,
    variante_du_chemin,
)
from cloud.reception import Contexte, ErreurApi, reception_router
from cloud.settings import CloudSettings
from cloud.stockage import DepotTravail, Stockage
from common.health import Readiness, health_router

# Types servis sous /media : sans cela, certains systèmes donnent à .ts le type d'un fichier
# de traduction Qt (text/vnd.trolltech.linguist).
mimetypes.add_type("application/vnd.apple.mpegurl", ".m3u8")
mimetypes.add_type("video/mp2t", ".ts")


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


def compter_refus(request: Request, code: str) -> None:
    """Envoi refusé par la réception (F4) : compté avec son code d'erreur (D8)."""
    if request.method == "PUT" and request.url.path.startswith("/api/v1/"):
        observer_reception(variante_du_chemin(request.url.path), code)


def create_app(settings: CloudSettings) -> FastAPI:
    ctx = Contexte(reserve=None, stockage=Stockage(settings.media_dir),
                   max_segment_octets=settings.max_segment_octets,
                   depot=DepotTravail(settings.travail_dir),
                   avance_substitution=settings.hls_avance_substitution)

    @asynccontextmanager
    async def cycle_de_vie(_: FastAPI) -> AsyncIterator[None]:
        collecteur = None
        if settings.database_url:
            ctx.reserve = ouvrir_reserve(settings.database_url, settings.db_pool_max)
            # File de travaux comptée par l'API : visible même si aucun worker ne tourne.
            collecteur = CollecteurTravaux(ctx.reserve)
            REGISTRY.register(collecteur)
        try:
            yield
        finally:
            if collecteur is not None:
                REGISTRY.unregister(collecteur)
            if ctx.reserve is not None:
                ctx.reserve.close()

    # /docs : documentation OpenAPI générée, qui fait foi pour le front (INTERFACES.md, 8).
    app = FastAPI(title="VidP-Edge — Cloud", redoc_url=None, lifespan=cycle_de_vie)

    @app.exception_handler(ErreurApi)
    async def erreur_api(request: Request, exc: ErreurApi) -> JSONResponse:
        compter_refus(request, exc.code)
        return exc.reponse()

    @app.exception_handler(RequestValidationError)
    async def requete_invalide(request: Request, exc: RequestValidationError) -> JSONResponse:
        # Même forme que les autres erreurs du contrat : {"erreur": …, "detail": …}.
        details = "; ".join(
            f"{'.'.join(str(x) for x in e['loc'])} : {e['msg']}" for e in exc.errors()
        )
        compter_refus(request, "invalide")
        return ErreurApi(422, "invalide", details).reponse()

    app.include_router(health_router(lambda: database_ready(settings)))
    app.include_router(metriques_router())
    app.include_router(reception_router(ctx))
    app.include_router(lecture_router(ctx))
    app.include_router(export_router(ctx))
    if settings.origines_cors():
        # CORS : le navigateur n'autorise une page d'une autre origine (ici le serveur de
        # développement du front) à lire les réponses que si le serveur l'accepte par ces
        # en-têtes. Lecture seule : GET uniquement.
        app.add_middleware(CORSMiddleware, allow_origins=settings.origines_cors(),
                           allow_methods=["GET"], allow_headers=["*"])
    # En développement, FastAPI sert les listes et les segments ; Nginx plus tard (D11).
    app.mount("/media", StaticFiles(directory=settings.media_dir, check_dir=False), name="media")
    return app

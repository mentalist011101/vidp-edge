"""Worker du Cloud (D11, S3-1) : vide la file de travaux, dans un conteneur séparé de l'API.

python -m cloud.worker : boucle de travail dans un fil, et à côté une petite API de santé
(`/healthz`, `/readyz`, D6). Les types de travaux traités sont choisis par CLOUD_WORKER_TYPES ;
on lance autant de conteneurs worker que la machine le permet (nombre et limites CPU par
configuration, D11).

Un traitement reçoit le travail pris et renvoie un résultat (dict JSON) ou lève une exception.
Il doit être idempotent : la file garantit « au moins une fois », pas « exactement une fois ».
"""

from __future__ import annotations

import logging
import signal
import socket
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

import psycopg
import uvicorn
from fastapi import FastAPI
from psycopg_pool import ConnectionPool

from cloud.app import database_ready
from cloud.db import migrer_avec_attente, ouvrir_reserve
from cloud.metriques import ATTENTE, DUREE, metriques_router
from cloud.settings import CloudSettings
from cloud.travaux import (
    Travail,
    attente_apres_echec,
    echouer,
    liberer_expires,
    prendre,
    terminer,
)
from common.health import health_router
from common.logs import setup_logging

log = logging.getLogger("cloud.worker")

Traitement = Callable[[Travail], dict[str, Any] | None]
# Fabrique d'un traitement à partir de la configuration et de la réserve de connexions.
Fabrique = Callable[[CloudSettings, ConnectionPool], Traitement]
T = TypeVar("T")


def _retranscription(settings: CloudSettings, reserve: ConnectionPool) -> Traitement:
    from cloud.retranscription import MoteurWhisper, Retranscription

    moteur = MoteurWhisper(settings.whisper_modele, dossier_modeles=settings.whisper_dossier,
                           threads=settings.whisper_threads, faisceau=settings.whisper_faisceau)
    return Retranscription(reserve, moteur, settings.travail_dir)


def _cloud_only(settings: CloudSettings, reserve: ConnectionPool) -> Traitement:
    from cloud.cloud_only import CloudOnly
    from cloud.stockage import DepotTravail, Stockage

    return CloudOnly(reserve, Stockage(settings.media_dir), DepotTravail(settings.travail_dir),
                     avance_substitution=settings.hls_avance_substitution)


# Traitements connus, par type de travail (contrat F4, section 7).
TRAITEMENTS: dict[str, Fabrique] = {
    "retranscription": _retranscription,
    "cloud-only": _cloud_only,
}


def _ident(travail: Travail) -> dict[str, Any]:
    """Champs de journal qui relient l'événement au travail et à l'élément traité (D8)."""
    return {"travail": travail.id, "type": travail.type, "cle": travail.cle,
            "video_id": travail.video_id, "tentative": travail.tentatives}


class Worker:
    def __init__(self, reserve: ConnectionPool, traitements: Mapping[str, Traitement], *,
                 nom: str, duree_limite_s: float, attente_vide_s: float = 2.0,
                 reprise_base_s: float = 30.0, reprise_plafond_s: float = 600.0) -> None:
        self.reserve = reserve
        self.traitements = dict(traitements)
        self.nom = nom
        self.duree_limite_s = duree_limite_s
        self.attente_vide_s = attente_vide_s
        self.reprise_base_s = reprise_base_s
        self.reprise_plafond_s = reprise_plafond_s

    def un_tour(self) -> bool:
        """Libère les travaux expirés, puis prend et traite un travail. False si rien à faire."""
        with self.reserve.connection() as conn:
            for lg in liberer_expires(conn):
                log.warning("durée limite dépassée", extra={
                    "travail": lg["id"], "type": lg["type"], "cle": lg["cle"],
                    "video_id": lg["video_id"], "tentative": lg["tentatives"],
                    "etat": lg["etat"], "ancien_worker": lg["worker"]})
        if not self.traitements:
            return False
        with self.reserve.connection() as conn:
            travail = prendre(conn, list(self.traitements), self.nom, self.duree_limite_s)
        if travail is None:
            return False
        log.info("travail pris", extra=_ident(travail))
        ATTENTE.labels(travail.type).observe(travail.attente_s)
        debut = time.monotonic()
        try:
            resultat = self.traitements[travail.type](travail)
        except Exception as exc:  # noqa: BLE001  (tout échec du traitement est rendu à la file)
            attente = attente_apres_echec(travail.tentatives, base_s=self.reprise_base_s,
                                          plafond_s=self.reprise_plafond_s)
            with self.reserve.connection() as conn:
                etat = echouer(conn, travail, f"{type(exc).__name__}: {exc}", attente_s=attente)
            DUREE.labels(travail.type, "echec").observe(time.monotonic() - debut)
            log.warning("travail échoué", exc_info=True, extra={
                **_ident(travail), "etat": etat, "attente_s": attente,
                "duree_s": round(time.monotonic() - debut, 3)})
            return True
        with self.reserve.connection() as conn:
            accepte = terminer(conn, travail, resultat)
        DUREE.labels(travail.type, "fait" if accepte else "ignore").observe(
            time.monotonic() - debut)
        if accepte:
            log.info("travail fait", extra={
                **_ident(travail), "duree_s": round(time.monotonic() - debut, 3)})
        else:
            log.warning("résultat ignoré : travail repris par un autre worker", extra={
                **_ident(travail), "duree_s": round(time.monotonic() - debut, 3)})
        return True

    def tourner(self, arret: threading.Event) -> None:
        """Boucle jusqu'à `arret` ; le travail en cours est fini avant de s'arrêter."""
        log.info("worker démarré", extra={"worker": self.nom, "types": sorted(self.traitements),
                                          "duree_limite_s": self.duree_limite_s})
        while not arret.is_set():
            try:
                occupe = self.un_tour()
            except psycopg.Error:
                log.warning("base injoignable, nouvel essai", exc_info=True)
                occupe = False
            if not occupe:
                arret.wait(self.attente_vide_s)
        log.info("worker arrêté", extra={"worker": self.nom})


def choisir_traitements(types: str, connus: Mapping[str, T]) -> dict[str, T]:
    """Types demandés par la configuration ; un type inconnu arrête le démarrage."""
    demandes = [t.strip() for t in types.split(",") if t.strip()]
    inconnus = sorted(set(demandes) - set(connus))
    if inconnus:
        raise ValueError(f"CLOUD_WORKER_TYPES : type(s) inconnu(s) {inconnus}, "
                         f"connus : {sorted(connus)}")
    return {t: connus[t] for t in demandes}


def create_health_app(settings: CloudSettings) -> FastAPI:
    app = FastAPI(title="VidP-Edge — worker Cloud", docs_url=None, redoc_url=None)
    app.include_router(health_router(lambda: database_ready(settings)))
    app.include_router(metriques_router())  # durées des traitements de ce worker (D8)
    return app


def main() -> None:
    settings = CloudSettings()
    setup_logging("cloud-worker", settings.log_level, "cloud")
    if not settings.database_url:
        raise SystemExit("CLOUD_DATABASE_URL est obligatoire pour un worker")
    fabriques = choisir_traitements(settings.worker_types, TRAITEMENTS)
    if not fabriques:
        log.warning("aucun type de travail configuré (CLOUD_WORKER_TYPES vide) : worker inactif")
    if settings.migrate_on_start:
        # Même verrou que l'API : sans risque si les deux démarrent ensemble.
        migrer_avec_attente(settings.database_url)
    reserve = ouvrir_reserve(settings.database_url, taille_max=2)
    traitements = {t: fabrique(settings, reserve) for t, fabrique in fabriques.items()}
    worker = Worker(reserve, traitements, nom=settings.worker_name or socket.gethostname(),
                    duree_limite_s=settings.worker_duree_limite_s,
                    attente_vide_s=settings.worker_attente_s,
                    reprise_base_s=settings.worker_reprise_base_s,
                    reprise_plafond_s=settings.worker_reprise_plafond_s)
    arret = threading.Event()
    # API de santé dans un fil : uvicorn n'y installe pas ses gestionnaires de signaux. Dans le
    # fil principal, uvicorn.run relancerait SIGTERM après son arrêt et tuerait le processus
    # avant la fin du travail en cours.
    sante = uvicorn.Server(uvicorn.Config(create_health_app(settings), host=settings.http_host,
                                          port=settings.http_port, log_config=None))
    fil_sante = threading.Thread(target=sante.run, name="sante", daemon=True)
    fil_sante.start()
    # SIGTERM (arrêt par l'orchestrateur) : finir le travail en cours, puis s'arrêter. Si cela
    # dépasse le délai de l'orchestrateur, le processus est tué et la durée limite remet le
    # travail en file.
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: arret.set())
    try:
        worker.tourner(arret)
    finally:
        sante.should_exit = True
        fil_sante.join(timeout=5)
        reserve.close()

if __name__ == "__main__":
    main()

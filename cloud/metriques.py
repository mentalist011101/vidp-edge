"""Métriques Prometheus du Cloud (D8, S4-1) : une mesure par étape du parcours d'un élément.

Parcours d'un élément au Cloud et métrique de chaque étape :

| Étape | Métrique |
|---|---|
| production sur l'Edge (`produit`) → réception (`recu`) | `vidp_cloud_reception_delai_secondes` |
| réception → mise en file | aucune : même transaction (#124) |
| disponible dans la file → pris par un worker | `vidp_cloud_travail_attente_secondes` |
| pris → fini | `vidp_cloud_travail_duree_secondes` |

S'y ajoutent les compteurs d'envois reçus par issue (`cree`, `deja_recu` ou le code d'erreur du
contrat : `conflit`, `video_inconnue`…), les octets acceptés, et le nombre de travaux par type et
par état, lu dans PostgreSQL à chaque collecte. Le délai de réception compare deux horloges
(Edge et Cloud) : il dépend de leur synchronisation (chrony, S4-2).

Noms et unités suivent les conventions de Prometheus (préfixe `vidp_cloud_`, secondes, octets,
`_total` ajouté aux compteurs). Point de collecte : `GET /metrics` de l'API et du worker.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from psycopg_pool import ConnectionPool

from cloud.travaux import compter

log = logging.getLogger("cloud.metriques")

# Bornes en secondes. Délai de réception : du direct (moins d'une seconde) au rattrapage après
# une longue coupure (plusieurs heures). Travaux : du bloc sans parole au transcodage lent.
BORNES_DELAI = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300, 900, 1800, 3600, 7200, 14400)
BORNES_TRAVAIL = (0.1, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600, 1800)

RECUS = Counter("vidp_cloud_recus", "Envois reçus par le Cloud (F4), par variante et par issue",
                ["variante", "issue"])
OCTETS = Counter("vidp_cloud_octets_recus",
                 "Octets acceptés (segments, blocs audio, morceaux de l'original)", ["variante"])
DELAI = Histogram("vidp_cloud_reception_delai_secondes",
                  "Délai entre la production sur l'Edge et la première réception au Cloud",
                  ["variante"], buckets=BORNES_DELAI)
ATTENTE = Histogram("vidp_cloud_travail_attente_secondes",
                    "Temps passé disponible dans la file avant d'être pris par un worker",
                    ["type"], buckets=BORNES_TRAVAIL)
DUREE = Histogram("vidp_cloud_travail_duree_secondes",
                  "Durée d'un traitement par un worker, par type et par issue "
                  "(fait, echec, ignore : résultat d'un travail repris par un autre worker)",
                  ["type", "issue"], buckets=BORNES_TRAVAIL)

# Segment de chemin de F4 → variante des métriques (envois sans variante dans leur clé).
_ROUTES = {"audio": "opus", "sous-titres": "st"}


def variante_du_chemin(chemin: str) -> str:
    """Variante d'un `PUT /api/v1/…` d'après son chemin, pour compter aussi les refus."""
    parties = chemin.strip("/").split("/")[2:]  # sans « api/v1 »
    if not parties:
        return "autre"
    if parties[0] == "segments" and len(parties) >= 4:
        return parties[3]
    if parties[0] == "videos":
        return "fin" if parties[-1] == "fin" else "video"
    return _ROUTES.get(parties[0], "autre")


def observer_reception(variante: str, issue: str, *, octets: int | None = None,
                       produit: datetime | None = None, recu: datetime | None = None) -> None:
    """Compte un envoi ; pour une première réception, ajoute octets et délai."""
    RECUS.labels(variante, issue).inc()
    if issue != "cree":
        return
    if octets:
        OCTETS.labels(variante).inc(octets)
    if produit is not None and recu is not None:
        # Négatif si l'horloge de l'Edge avance : gardé à 0 dans l'histogramme, l'écart d'horloge
        # étant mesuré à part (S4-2).
        DELAI.labels(variante).observe(max((recu - produit).total_seconds(), 0.0))


class CollecteurTravaux(Collector):
    """`vidp_cloud_travaux{type, etat}` : lu dans PostgreSQL à chaque collecte."""

    def __init__(self, reserve: ConnectionPool, *, delai_s: float = 2.0) -> None:
        self.reserve = reserve
        self.delai_s = delai_s

    def collect(self) -> Iterator[GaugeMetricFamily]:
        famille = GaugeMetricFamily("vidp_cloud_travaux",
                                    "Travaux dans la file, par type et par état",
                                    labels=["type", "etat"])
        try:
            with self.reserve.connection(timeout=self.delai_s) as conn:
                comptes = compter(conn)
        except Exception:  # noqa: BLE001  (une base injoignable ne doit pas casser /metrics)
            log.warning("file de travaux illisible pour les métriques", exc_info=True)
            return
        for (type_, etat), n in sorted(comptes.items()):
            famille.add_metric([type_, etat], n)
        yield famille


def metriques_router() -> APIRouter:
    """`GET /metrics` au format texte de Prometheus (registre par défaut du processus)."""
    router = APIRouter()

    @router.get("/metrics", include_in_schema=False)
    def metriques() -> Response:
        return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)

    return router

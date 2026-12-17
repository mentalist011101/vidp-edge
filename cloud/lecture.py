"""API de lecture du Cloud (F5) : JSON pour le front React (INTERFACES.md, section 8).

Lecture seule : rien ici n'écrit en base. Les champs reprennent les noms du contrat.

- `etat` : `traitee` quand la fin est reçue et que chaque variante déclarée a sa suite continue
  complète jusqu'au dernier segment ; sinon `en_cours`.
- `duree_s` : position de la fin du dernier segment pour une vidéo traitée, `null` sinon
  (le front affiche « direct »).
- `retard_s` = maintenant − (`debut` + fin du dernier segment continu reçu), la variante la
  plus avancée faisant foi (en pratique le 360p, envoyé en premier, D1) ; `null` pour une
  vidéo traitée, dont le retard n'a plus de sens. Proposition en attente de validation.
- `langue` : langue la plus fréquente parmi les blocs avec voix (version finale d'un bloc si
  elle existe, sinon brouillon).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter
from psycopg import Connection
from pydantic import BaseModel

from cloud.reception import Contexte, ErreurApi, Ident, exiger_reserve
from cloud.stockage import Stockage
from common.timeutil import format_utc


class VideoResume(BaseModel):
    """Une ligne de `GET /api/v1/videos`."""

    id: str
    titre: str
    site: str
    etat: Literal["en_cours", "traitee"]
    debut: str
    duree_s: float | None
    retard_s: float | None
    langue: Literal["fr", "en"] | None


class Replique(BaseModel):
    t: float
    fin: float
    texte: str
    langue: Literal["fr", "en"] | None
    version: Literal["brouillon", "finale"]


class VideoDetail(VideoResume):
    """`GET /api/v1/videos/{node}/{video}`."""

    hls: str
    transcription: list[Replique]


@dataclass(frozen=True)
class Suite:
    """Suite continue de segments d'une variante, depuis le numéro 0."""

    nombre: int  # segments 0 … nombre − 1
    fin_s: float  # position de la fin du dernier


# Suite continue par vidéo et variante : un segment en fait partie si son numéro égale son
# rang (0, 1, 2…) ; après un trou, numéro > rang pour tous les suivants.
_SUITES = """
SELECT video_id, variante, count(*) AS nombre, max(debut_s + duree_s) AS fin_s
FROM (SELECT video_id, variante, numero, debut_s, duree_s,
             row_number() OVER (PARTITION BY video_id, variante ORDER BY numero) - 1 AS rang
      FROM segments
      WHERE %(video_id)s::bigint IS NULL OR video_id = %(video_id)s) s
WHERE numero = rang
GROUP BY video_id, variante
"""

# Une version par bloc : la finale si elle existe, sinon le brouillon. Les trois requêtes
# prennent un paramètre `video_id` : une vidéo, ou toutes si NULL.
_MEILLEURS_BLOCS = """
SELECT DISTINCT ON (video_id, bloc) video_id, bloc, version, voix, langue, repliques
FROM sous_titres
WHERE %(video_id)s::bigint IS NULL OR video_id = %(video_id)s
ORDER BY video_id, bloc, (version = 'finale') DESC
"""


def _suites(conn: Connection, video_id: int | None) -> dict[int, dict[str, Suite]]:
    suites: dict[int, dict[str, Suite]] = {}
    for r in conn.execute(_SUITES, {"video_id": video_id}):
        suites.setdefault(r["video_id"], {})[r["variante"]] = Suite(r["nombre"], r["fin_s"])
    return suites


# Même choix de version par bloc que _MEILLEURS_BLOCS, puis la langue la plus fréquente.
_LANGUES = """
WITH meilleurs AS (
    SELECT DISTINCT ON (video_id, bloc) video_id, voix, langue
    FROM sous_titres
    WHERE %(video_id)s::bigint IS NULL OR video_id = %(video_id)s
    ORDER BY video_id, bloc, (version = 'finale') DESC
)
SELECT DISTINCT ON (video_id) video_id, langue
FROM (SELECT video_id, langue, count(*) AS n FROM meilleurs
      WHERE voix AND langue IS NOT NULL GROUP BY video_id, langue) c
ORDER BY video_id, n DESC, langue
"""


def _langues(conn: Connection, video_id: int | None) -> dict[int, str]:
    """Langue la plus fréquente par vidéo ; à égalité, ordre alphabétique (stable)."""
    return {r["video_id"]: r["langue"] for r in conn.execute(_LANGUES, {"video_id": video_id})}


def etat_video(ligne: dict[str, Any], suites: dict[str, Suite]) -> str:
    dernier = ligne["fin_dernier_segment"]
    if dernier is None:
        return "en_cours"
    complet = all(
        suites.get(v, Suite(0, 0.0)).nombre == dernier + 1 for v in ligne["variantes"]
    )
    return "traitee" if complet else "en_cours"


def fin_continue_s(suites: dict[str, Suite]) -> float:
    """Fin du dernier segment continu reçu, variante la plus avancée ; 0 sans segment."""
    return max((s.fin_s for s in suites.values()), default=0.0)


def resumer(ligne: dict[str, Any], suites: dict[str, Suite], langue: str | None,
            maintenant: datetime) -> VideoResume:
    etat = etat_video(ligne, suites)
    fin_s = fin_continue_s(suites)
    retard = None
    if etat == "en_cours":
        retard = round((maintenant - ligne["debut"]).total_seconds() - fin_s, 1)
    return VideoResume(
        id=f"{ligne['node']}/{ligne['video']}",
        titre=ligne["titre"],
        site=ligne["node"],
        etat=etat,
        debut=format_utc(ligne["debut"]),
        duree_s=round(fin_s, 3) if etat == "traitee" else None,
        retard_s=retard,
        langue=langue,
    )


_VIDEOS = ("SELECT id, node, video, titre, debut, variantes, fin_dernier_segment FROM videos"
           " WHERE %(node)s::text IS NULL OR (node = %(node)s AND video = %(video)s)"
           " ORDER BY debut DESC, id")


def lister(ctx: Contexte) -> list[VideoResume]:
    maintenant = datetime.now(UTC)
    with exiger_reserve(ctx).connection() as conn:
        lignes = conn.execute(_VIDEOS, {"node": None, "video": None}).fetchall()
        suites = _suites(conn, None)
        langues = _langues(conn, None)
    return [resumer(lg, suites.get(lg["id"], {}), langues.get(lg["id"]), maintenant)
            for lg in lignes]


def transcrire(conn: Connection, video_id: int) -> list[Replique]:
    """Répliques de la vidéo dans l'ordre du temps, une version par bloc (finale d'abord)."""
    blocs = conn.execute(_MEILLEURS_BLOCS, {"video_id": video_id}).fetchall()
    return sorted(
        (Replique(t=s["debut_s"], fin=s["fin_s"], texte=s["texte"], langue=b["langue"],
                  version=b["version"])
         for b in blocs for s in b["repliques"]),
        key=lambda r: (r.t, r.fin),
    )


def trouver_video(conn: Connection, node: str, video: str) -> dict[str, Any]:
    ligne = conn.execute(_VIDEOS, {"node": node, "video": video}).fetchone()
    if ligne is None:
        raise ErreurApi(404, "video_inconnue", f"{node}/{video} inconnue")
    return ligne


def detailler(ctx: Contexte, node: str, video: str) -> VideoDetail:
    maintenant = datetime.now(UTC)
    with exiger_reserve(ctx).connection() as conn:
        ligne = trouver_video(conn, node, video)
        suites = _suites(conn, ligne["id"]).get(ligne["id"], {})
        langue = _langues(conn, ligne["id"]).get(ligne["id"])
        transcription = transcrire(conn, ligne["id"])
    resume = resumer(ligne, suites, langue, maintenant)
    return VideoDetail(**resume.model_dump(), hls=Stockage.url_maitresse(node, video),
                       transcription=transcription)


def lecture_router(ctx: Contexte) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["lecture (Cloud → front)"])

    @router.get("/videos")
    def get_videos() -> list[VideoResume]:
        return lister(ctx)

    @router.get("/videos/{node}/{video}")
    def get_video(node: Ident, video: Ident) -> VideoDetail:
        return detailler(ctx, node, video)

    return router

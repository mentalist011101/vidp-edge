"""API de réception du Cloud (F4) : PUT idempotents adressés par la clé d'envoi (D3).

Chaque écriture est un PUT dont l'adresse est la clé de l'élément : rejouer la même requête
ne change rien et répond « déjà reçu » (200). Même clé avec un autre contenu : 409. Les
codes suivent docs/INTERFACES.md, section 7 ; l'Edge réessaie seulement sur 404 et 5xx.

Un segment reçu est d'abord écrit sur disque, puis inscrit en base, puis les listes HLS de
sa vidéo sont réécrites (F6). Ces trois étapes se font sous un verrou de la ligne de la vidéo
(`SELECT … FOR UPDATE`) : deux envois simultanés de la même vidéo passent l'un après l'autre,
si bien qu'un fichier n'est jamais écrasé par un envoi refusé et qu'une liste n'est jamais
remplacée par une version plus ancienne.

Un bloc audio Opus, ou un morceau de l'original d'une vidéo en traitement `cloud`, n'est pas
publié : il est écrit dans le volume de travail, inscrit dans `recus`, et un travail est mis
en file dans la même transaction (contrat F4 du 2026-12-22, D11). Si la transaction échoue,
l'Edge réessaie et le travail n'est jamais perdu.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from psycopg import Connection
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from cloud.hls import (
    LISTE_COMPLETE,
    PRINCIPALE,
    REPLI,
    SegmentHls,
    VarianteHls,
    debit_crete,
    entrees_avec_repli,
    liste_complete_vod,
    liste_maitresse,
    liste_variante,
    texte_liste,
)
from cloud.metriques import observer_reception
from cloud.stockage import DepotTravail, Stockage
from cloud.travaux import enfiler
from common.contrat import HORODATAGE, IDENT, SousTitres, VideoMeta
from common.ids import EventId

log = logging.getLogger("cloud.reception")

# Débit annoncé dans la liste maîtresse tant qu'aucun segment de la variante n'est arrivé :
# plafonds vidéo de S0-4 (INTERFACES.md, section 5). Ensuite : débit de crête mesuré.
DEBIT_NOMINAL = {"360p": 800_000, "480p": 1_500_000}

# Travail du mode Cloud-only, un par morceau de l'original (contrat F4, section 7).
TYPE_CLOUD_ONLY = "cloud-only"

Ident = Annotated[str, PathParam(pattern=IDENT)]


class ErreurApi(Exception):
    """Erreur rendue au client sous la forme {"erreur": code, "detail": texte}."""

    def __init__(self, statut: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.statut, self.code, self.detail = statut, code, detail

    def reponse(self) -> JSONResponse:
        return JSONResponse({"erreur": self.code, "detail": self.detail}, status_code=self.statut)


class Fin(BaseModel):
    """Corps de `PUT …/fin` (INTERFACES.md, section 7). À déplacer dans common/contrat.py."""

    model_config = ConfigDict(extra="forbid")
    dernier_segment: int = Field(ge=0)
    fin: str = Field(pattern=HORODATAGE)


@dataclass(frozen=True)
class EntetesSegment:
    sha256: str
    duree_s: float
    debut_s: float
    reprise: int
    produit: str


@dataclass
class Contexte:
    """Ce dont la réception a besoin ; `reserve` vaut None si la base n'est pas configurée."""

    reserve: ConnectionPool | None
    stockage: Stockage
    max_segment_octets: int
    depot: DepotTravail
    # Avance du 360p (en segments) à partir de laquelle un 480p en retard est remplacé par le
    # 360p dans la liste 480p (S3-3) ; 0 : jamais.
    avance_substitution: int = 2


def instant(texte: str) -> datetime:
    """Horodatage du contrat (…Z) en datetime avec fuseau."""
    return datetime.fromisoformat(texte)


def empreinte_json(modele: BaseModel) -> str:
    """SHA-256 d'un corps JSON sous forme canonique (clés triées) : compare deux envois."""
    texte = json.dumps(modele.model_dump(mode="json", by_alias=True), sort_keys=True,
                       separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(texte.encode()).hexdigest()


def repondre(event: EventId, cree: bool, *, genre: str | None = None,
             **journal: Any) -> JSONResponse:
    """Réponse 201 ou 200 du contrat ; journal et métriques (D8). `genre` : variante des
    métriques pour un envoi dont la clé n'en a pas (`video`, `fin`)."""
    statut = "cree" if cree else "deja_recu"
    produit = journal.get("produit")
    observer_reception(event.variante or genre or "autre", statut, octets=journal.get("octets"),
                       produit=instant(produit) if produit else None, recu=datetime.now(UTC))
    log.info("reçu" if cree else "déjà reçu",
             extra={**event.log_fields(), "statut": statut, **journal})
    return JSONResponse({"cle": event.key(), "statut": statut}, status_code=201 if cree else 200)


def conflit(event: EventId) -> ErreurApi:
    log.warning("conflit", extra={**event.log_fields(), "statut": "conflit"})
    return ErreurApi(409, "conflit", f"{event.key()} déjà reçu avec un autre contenu")


def exiger_reserve(ctx: Contexte) -> ConnectionPool:
    """La réserve de connexions, ou 503 si la base n'est pas configurée."""
    if ctx.reserve is None:
        raise ErreurApi(503, "base_indisponible", "CLOUD_DATABASE_URL non définie")
    return ctx.reserve


def verrouiller_video(conn: Connection, node: str, video: str) -> dict[str, Any]:
    ligne = conn.execute(
        "SELECT id, segment_s, variantes, traitement, fin_dernier_segment, fin_produit"
        " FROM videos WHERE node = %s AND video = %s FOR UPDATE",
        (node, video),
    ).fetchone()
    if ligne is None:
        raise ErreurApi(404, "video_inconnue", f"{node}/{video} : video.json pas encore reçu")
    return ligne


def lire_segments_hls(conn: Connection, video_id: int, variante: str) -> list[SegmentHls]:
    return [
        SegmentHls(r["numero"], r["reprise"], r["duree_s"], r["octets"])
        for r in conn.execute(
            "SELECT numero, reprise, duree_s, octets FROM segments"
            " WHERE video_id = %s AND variante = %s",
            (video_id, variante),
        )
    ]


def liste_principale(conn: Connection, stockage: Stockage, node: str, video: str,
                     ligne: dict[str, Any], segments: list[SegmentHls], avance: int) -> str:
    """Écrit la liste 480p, 360p substitués compris (S3-3) ; renvoie le nom de la liste à
    mettre dans la liste maîtresse : `complet.m3u8` si tout le 480p est arrivé après une
    substitution, sinon `index.m3u8`."""
    deja = {r["numero"] for r in conn.execute(
        "SELECT numero FROM substitutions WHERE video_id = %s", (ligne["id"],))}
    repli = lire_segments_hls(conn, ligne["id"], REPLI)
    entrees, nouveaux = entrees_avec_repli(segments, repli, deja_substitues=deja, avance=avance)
    maintenant = datetime.now(UTC)
    for numero in nouveaux:
        conn.execute(
            "INSERT INTO substitutions (video_id, numero, publie) VALUES (%s, %s, %s)",
            (ligne["id"], numero, maintenant),
        )
        log.info("substitution", extra={**EventId(node, video, numero, PRINCIPALE).log_fields(),
                                        "remplace_par": REPLI})
    fin = ligne["fin_dernier_segment"]
    stockage.ecrire_liste_variante(node, video, PRINCIPALE, texte_liste(
        entrees, nominale_s=ligne["segment_s"], dernier_segment=fin))
    if not (deja or nouveaux):
        return "index.m3u8"
    complet = liste_complete_vod(segments, nominale_s=ligne["segment_s"], dernier_segment=fin)
    if complet is None:
        return "index.m3u8"
    stockage.ecrire_liste_variante(node, video, PRINCIPALE, complet, nom=LISTE_COMPLETE)
    return LISTE_COMPLETE


def ecrire_listes(conn: Connection, stockage: Stockage, node: str, video: str,
                  ligne: dict[str, Any], avance: int = 2) -> None:
    """Réécrit la liste de chaque variante et la liste maîtresse depuis la base.

    La liste 480p emprunte le 360p là où le 480p est en retard, si la vidéo déclare les deux
    variantes (S0-3, S3-3)."""
    variantes = []
    for variante in ligne["variantes"]:
        segments = lire_segments_hls(conn, ligne["id"], variante)
        nom = "index.m3u8"
        if variante == PRINCIPALE and REPLI in ligne["variantes"]:
            nom = liste_principale(conn, stockage, node, video, ligne, segments, avance)
        else:
            texte = liste_variante(segments, nominale_s=ligne["segment_s"],
                                   dernier_segment=ligne["fin_dernier_segment"])
            stockage.ecrire_liste_variante(node, video, variante, texte)
        debit = debit_crete(segments) or DEBIT_NOMINAL[variante]
        variantes.append(VarianteHls(variante, debit, nom))
    stockage.ecrire_liste_maitresse(node, video, liste_maitresse(variantes))


def recevoir_video(ctx: Contexte, node: str, video: str, meta: VideoMeta) -> JSONResponse:
    event = EventId(node, video)
    if (meta.node, meta.video) != (node, video):
        raise ErreurApi(422, "cle_incoherente", "node ou video du corps ≠ adresse")
    empreinte = empreinte_json(meta)
    with exiger_reserve(ctx).connection() as conn, conn.transaction():
        ligne = conn.execute(
            "INSERT INTO videos (node, video, titre, mode, debut, segment_s, bloc_audio_s,"
            " variantes, audio, traitement, empreinte, recu)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " ON CONFLICT (node, video) DO NOTHING"
            " RETURNING id, segment_s, variantes, fin_dernier_segment",
            (node, video, meta.titre, meta.mode, instant(meta.debut), meta.segment_s,
             meta.bloc_audio_s, list(meta.variantes), meta.audio, meta.traitement, empreinte,
             datetime.now(UTC)),
        ).fetchone()
        if ligne is None:
            existante = conn.execute(
                "SELECT empreinte FROM videos WHERE node = %s AND video = %s", (node, video)
            ).fetchone()
            if existante["empreinte"] != empreinte:
                raise conflit(event)
            return repondre(event, cree=False, genre="video")
        # Listes vides dès la création : l'adresse de la vidéo existe avant le premier segment.
        ecrire_listes(conn, ctx.stockage, node, video, ligne, ctx.avance_substitution)
    return repondre(event, cree=True, genre="video", debut=meta.debut)


def recevoir_segment(ctx: Contexte, node: str, video: str, variante: str, numero: int,
                     corps: bytes, entetes: EntetesSegment) -> JSONResponse:
    event = EventId(node, video, numero, variante)
    if hashlib.sha256(corps).hexdigest() != entetes.sha256:
        raise ErreurApi(422, "empreinte_incorrecte", "X-VidP-Sha256 ne correspond pas au corps")
    with exiger_reserve(ctx).connection() as conn, conn.transaction():
        ligne = verrouiller_video(conn, node, video)
        if variante not in ligne["variantes"]:
            raise ErreurApi(422, "variante_non_declaree", f"{variante} absente de video.json")
        existant = sha_segment(conn, ligne["id"], variante, numero)
        if existant is not None:
            if existant != entetes.sha256:
                raise conflit(event)
            return repondre(event, cree=False)
        publier_segment(conn, ctx.stockage, ligne, node, video, variante, numero, corps, entetes,
                        avance=ctx.avance_substitution)
    return repondre(event, cree=True, produit=entetes.produit, octets=len(corps))


def sha_segment(conn: Connection, video_id: int, variante: str, numero: int) -> str | None:
    """Empreinte du segment déjà publié, ou None."""
    existant = conn.execute(
        "SELECT sha256 FROM segments WHERE video_id = %s AND variante = %s AND numero = %s",
        (video_id, variante, numero),
    ).fetchone()
    return None if existant is None else existant["sha256"]


def publier_segment(conn: Connection, stockage: Stockage, ligne: dict[str, Any], node: str,
                    video: str, variante: str, numero: int, corps: bytes,
                    entetes: EntetesSegment, *, avance: int = 2) -> None:
    """Fichier, ligne de `segments`, listes HLS (F6). La vidéo doit être verrouillée
    (`verrouiller_video`) ; sert à la réception et au mode Cloud-only."""
    stockage.ecrire_segment(node, video, variante, numero, corps)
    conn.execute(
        "INSERT INTO segments (video_id, variante, numero, reprise, debut_s, duree_s,"
        " octets, sha256, produit, recu) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (ligne["id"], variante, numero, entetes.reprise, entetes.debut_s, entetes.duree_s,
         len(corps), entetes.sha256, instant(entetes.produit), datetime.now(UTC)),
    )
    ecrire_listes(conn, stockage, node, video, ligne, avance)


def enfiler_traitement(conn: Connection, event: EventId, numero: int, video_id: int,
                       chemin: str, entetes: EntetesSegment) -> int | None:
    """Met en file le travail de l'élément reçu, avec la clé de l'envoi (contrat F4)."""
    # Import ici : cloud.retranscription importe déjà ce module (inscription des sous-titres).
    from cloud.retranscription import Bloc, enfiler_retranscription

    if event.variante == "opus":
        bloc = Bloc(node=event.node, video=event.video, bloc=numero,
                    reprise=entetes.reprise, debut_s=entetes.debut_s,
                    duree_s=entetes.duree_s, chemin=chemin)
        return enfiler_retranscription(conn, video_id, bloc)
    return enfiler(conn, TYPE_CLOUD_ONLY, event.key(), video_id=video_id, donnees={
        "node": event.node, "video": event.video, "numero": numero,
        "reprise": entetes.reprise, "debut_s": entetes.debut_s, "duree_s": entetes.duree_s,
        "chemin": chemin,
    })


def recevoir_pour_traitement(ctx: Contexte, node: str, video: str, variante: str, numero: int,
                             corps: bytes, entetes: EntetesSegment) -> JSONResponse:
    """Bloc Opus ou morceau de l'original : volume de travail, `recus`, puis travail en file."""
    event = EventId(node, video, numero, variante)
    if hashlib.sha256(corps).hexdigest() != entetes.sha256:
        raise ErreurApi(422, "empreinte_incorrecte", "X-VidP-Sha256 ne correspond pas au corps")
    with exiger_reserve(ctx).connection() as conn, conn.transaction():
        ligne = verrouiller_video(conn, node, video)
        if variante == "original" and ligne["traitement"] != "cloud":
            raise ErreurApi(422, "traitement_edge",
                            "morceau de l'original pour une vidéo en traitement edge")
        existant = conn.execute(
            "SELECT sha256 FROM recus WHERE video_id = %s AND variante = %s AND numero = %s",
            (ligne["id"], variante, numero),
        ).fetchone()
        if existant is not None:
            if existant["sha256"] != entetes.sha256:
                raise conflit(event)
            return repondre(event, cree=False)
        chemin = ctx.depot.ecrire(node, video, variante, numero, corps)
        conn.execute(
            "INSERT INTO recus (video_id, variante, numero, reprise, debut_s, duree_s,"
            " octets, sha256, produit, recu) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (ligne["id"], variante, numero, entetes.reprise, entetes.debut_s, entetes.duree_s,
             len(corps), entetes.sha256, instant(entetes.produit), datetime.now(UTC)),
        )
        travail = enfiler_traitement(conn, event, numero, ligne["id"], str(chemin), entetes)
    return repondre(event, cree=True, produit=entetes.produit, octets=len(corps),
                    travail=travail)


def inserer_sous_titres(conn: Connection, video_id: int, st: SousTitres,
                        empreinte: str) -> bool:
    """Inscrit les sous-titres d'un bloc ; False si cette version du bloc existe déjà."""
    insere = conn.execute(
        "INSERT INTO sous_titres (video_id, bloc, version, reprise, debut_s, duree_s, modele,"
        " voix, langue, proba_langue, incertain, calcul_s, repliques, empreinte, produit,"
        " recu) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " ON CONFLICT (video_id, bloc, version) DO NOTHING RETURNING bloc",
        (video_id, st.bloc, st.version, st.reprise, st.debut_s, st.duree_s, st.modele,
         st.voix, st.langue, st.proba_langue, st.incertain, st.calcul_s,
         Jsonb([s.model_dump() for s in st.segments]), empreinte, instant(st.produit),
         datetime.now(UTC)),
    ).fetchone()
    return insere is not None


def recevoir_sous_titres(ctx: Contexte, node: str, video: str, bloc: int,
                         st: SousTitres) -> JSONResponse:
    event = EventId(node, video, bloc, "st")
    if (st.node, st.video, st.bloc) != (node, video, bloc):
        raise ErreurApi(422, "cle_incoherente", "node, video ou bloc du corps ≠ adresse")
    empreinte = empreinte_json(st)
    with exiger_reserve(ctx).connection() as conn, conn.transaction():
        video_id = conn.execute(
            "SELECT id FROM videos WHERE node = %s AND video = %s", (node, video)
        ).fetchone()
        if video_id is None:
            raise ErreurApi(404, "video_inconnue", f"{node}/{video} : video.json pas encore reçu")
        insere = inserer_sous_titres(conn, video_id["id"], st, empreinte)
        if not insere:
            existante = conn.execute(
                "SELECT empreinte FROM sous_titres"
                " WHERE video_id = %s AND bloc = %s AND version = %s",
                (video_id["id"], bloc, st.version),
            ).fetchone()
            if existante["empreinte"] != empreinte:
                raise conflit(event)
            return repondre(event, cree=False)
    return repondre(event, cree=True, produit=st.produit, version=st.version)


def recevoir_fin(ctx: Contexte, node: str, video: str, fin: Fin) -> JSONResponse:
    event = EventId(node, video)
    with exiger_reserve(ctx).connection() as conn, conn.transaction():
        ligne = verrouiller_video(conn, node, video)
        if ligne["fin_dernier_segment"] is not None:
            if (ligne["fin_dernier_segment"], ligne["fin_produit"]) != (
                fin.dernier_segment, instant(fin.fin)
            ):
                raise conflit(event)
            return repondre(event, cree=False, genre="fin")
        conn.execute(
            "UPDATE videos SET fin_dernier_segment = %s, fin_produit = %s, fin_recu = %s"
            " WHERE id = %s",
            (fin.dernier_segment, instant(fin.fin), datetime.now(UTC), ligne["id"]),
        )
        ligne["fin_dernier_segment"] = fin.dernier_segment
        ecrire_listes(conn, ctx.stockage, node, video, ligne, ctx.avance_substitution)
        if ligne["traitement"] == "cloud":
            # Le dernier bloc audio, plus court, n'est déterminé qu'à la fin (mode Cloud-only).
            enfiler(conn, TYPE_CLOUD_ONLY, event.key(), video_id=ligne["id"],
                    donnees={"node": node, "video": video, "fin": True})
    return repondre(event, cree=True, genre="fin", fin=fin.fin, dernier_segment=fin.dernier_segment)


async def lire_corps(request: Request, maximum: int) -> bytes:
    """Corps de la requête, refusé au-delà de `maximum` octets sans tout lire.

    422 et non 413 : le contrat (section 7) ne connaît que 422 pour un envoi invalide, et
    l'envoyeur ne réessaie pas un 422 ; un 413 serait réessayé sans fin.
    """
    longueur = request.headers.get("content-length")
    if longueur is not None and longueur.isdigit() and int(longueur) > maximum:
        raise ErreurApi(422, "trop_gros", f"segment de plus de {maximum} octets")
    morceaux, total = [], 0
    async for morceau in request.stream():
        total += len(morceau)
        if total > maximum:
            raise ErreurApi(422, "trop_gros", f"segment de plus de {maximum} octets")
        morceaux.append(morceau)
    if total == 0:
        raise ErreurApi(422, "corps_vide", "segment vide")
    return b"".join(morceaux)


def lire_entetes(
    sha256: Annotated[str, Header(alias="X-VidP-Sha256", pattern=r"^[0-9a-f]{64}$")],
    duree_s: Annotated[float, Header(alias="X-VidP-Duree-S", gt=0)],
    debut_s: Annotated[float, Header(alias="X-VidP-Debut-S", ge=0)],
    reprise: Annotated[int, Header(alias="X-VidP-Reprise", ge=0)],
    produit: Annotated[str, Header(alias="X-VidP-Produit", pattern=HORODATAGE)],
) -> EntetesSegment:
    """En-têtes communs à un segment, un morceau de l'original et un bloc audio (F4)."""
    return EntetesSegment(sha256, duree_s, debut_s, reprise, produit)


def reception_router(ctx: Contexte) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["réception (Edge → Cloud)"])

    @router.put("/videos/{node}/{video}", status_code=201)
    def put_video(node: Ident, video: Ident, meta: VideoMeta) -> JSONResponse:
        return recevoir_video(ctx, node, video, meta)

    @router.put("/videos/{node}/{video}/fin", status_code=201)
    def put_fin(node: Ident, video: Ident, fin: Fin) -> JSONResponse:
        return recevoir_fin(ctx, node, video, fin)

    @router.put("/sous-titres/{node}/{video}/{bloc}", status_code=201)
    def put_sous_titres(node: Ident, video: Ident, bloc: Annotated[int, PathParam(ge=0)],
                        st: SousTitres) -> JSONResponse:
        return recevoir_sous_titres(ctx, node, video, bloc, st)

    @router.put("/segments/{node}/{video}/{variante}/{numero}", status_code=201)
    async def put_segment(
        request: Request,
        node: Ident,
        video: Ident,
        variante: Literal["360p", "480p", "original"],
        numero: Annotated[int, PathParam(ge=0)],
        entetes: Annotated[EntetesSegment, Depends(lire_entetes)],
    ) -> JSONResponse:
        """Corps : octets du segment MPEG-TS (`Content-Type: video/mp2t`).

        `original` : morceau de l'original, accepté seulement en traitement `cloud` ; jamais
        dans les listes HLS.
        """
        corps = await lire_corps(request, ctx.max_segment_octets)
        recevoir = recevoir_pour_traitement if variante == "original" else recevoir_segment
        return await run_in_threadpool(
            recevoir, ctx, node, video, variante, numero, corps, entetes
        )

    @router.put("/audio/{node}/{video}/{bloc}", status_code=201)
    async def put_audio(
        request: Request,
        node: Ident,
        video: Ident,
        bloc: Annotated[int, PathParam(ge=0)],
        entetes: Annotated[EntetesSegment, Depends(lire_entetes)],
    ) -> JSONResponse:
        """Corps : octets du bloc audio Opus (`Content-Type: audio/ogg`) ; mêmes en-têtes."""
        corps = await lire_corps(request, ctx.max_segment_octets)
        return await run_in_threadpool(
            recevoir_pour_traitement, ctx, node, video, "opus", bloc, corps, entetes
        )

    return router

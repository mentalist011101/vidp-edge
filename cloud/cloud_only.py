"""Mode Cloud-only (S3-1) : le Cloud fait ce que l'Edge fait en Edge-first.

Un travail `cloud-only` par morceau de l'original reçu (contrat F4, section 7 ; clé
`edge-a/<video>/<n>/original`). Le worker :

1. **transcode** le morceau *n* en segments 360p et 480p numérotés *n*, avec les réglages du
   découpeur de l'Edge (H.264 veryfast, CRF 23 plafonné, image clé toutes les 2 s, AAC ; même
   commande que le rattrapage de l'Edge, `edge/paliers.py`), et les publie (`segments`, listes
   HLS) comme la réception le fait pour un segment de l'Edge ;
2. **prépare les blocs audio de 30 s** dès qu'ils sont déterminés (décision de Luciano du
   2026-12-22) : même découpage que l'Edge (INTERFACES.md, section 3), alignés sur le début de
   chaque reprise, plus court en fin de reprise, numérotés à la suite d'une reprise à l'autre.
   Chaque bloc est extrait en WAV 16 kHz mono dans le volume de travail, puis mis en file pour
   la retranscription (#122) : même modèle final qu'en Edge-first (D7).

Un bloc n'est déterminé que si tous les morceaux depuis le numéro 0 jusqu'à sa fin sont
arrivés : c'est la seule façon de connaître le début de chaque reprise et la numérotation des
blocs. Un morceau en retard retarde donc les blocs suivants, sans rien perdre.

`PUT …/fin` d'une vidéo en traitement `cloud` met aussi en file un travail `cloud-only`, avec
la clé de cet envoi (`edge-a/<video>/-/-`) : il ne prépare que les blocs, dont le dernier,
plus court, qui n'est déterminé qu'à la fin.

Rejouer un travail ne refait rien de ce qui existe (segment publié, bloc déjà en file).
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, Field

from cloud.reception import EntetesSegment, publier_segment, sha_segment, verrouiller_video
from cloud.retranscription import TYPE as TYPE_RETRANSCRIPTION
from cloud.retranscription import Bloc, cle, enfiler_retranscription
from cloud.stockage import DepotTravail, Stockage
from cloud.travaux import Travail
from common.timeutil import utc_now

log = logging.getLogger("cloud.cloud_only")

TYPE = "cloud-only"
# Réglages du découpeur de l'Edge (S0-4, S1-a ; edge/decoupeur.py et edge/paliers.py).
IMAGE_CLE_S = 2
PLAFONDS_KBITS = {"360p": 800, "480p": 1500}
HAUTEURS = {"360p": 360, "480p": 480}
FREQUENCE = 16_000
# Tolérance sur les bornes (s) : en deçà, un reste de bloc n'en fait pas un nouveau.
EPS = 0.05


class Fin(BaseModel):
    """`donnees` du travail mis en file par `PUT …/fin` : préparer les derniers blocs."""

    model_config = ConfigDict(extra="forbid")

    node: str
    video: str
    fin: bool


class Morceau(BaseModel):
    """`donnees` d'un travail cloud-only : le morceau reçu et sa place dans la vidéo."""

    model_config = ConfigDict(extra="forbid")

    node: str
    video: str
    numero: int = Field(ge=0)
    reprise: int = Field(ge=0)
    debut_s: float = Field(ge=0)
    duree_s: float = Field(gt=0)
    chemin: str  # relatif au volume de travail


@dataclass(frozen=True)
class Recu:
    """Un morceau de l'original inscrit dans `recus`."""

    numero: int
    reprise: int
    debut_s: float
    duree_s: float

    @property
    def fin_s(self) -> float:
        return self.debut_s + self.duree_s


@dataclass(frozen=True)
class PlanBloc:
    """Un bloc audio déterminé : numéro, place dans la vidéo, morceaux qui le couvrent."""

    bloc: int
    reprise: int
    debut_s: float
    duree_s: float
    morceaux: tuple[Recu, ...]


def prefixe_contigu(recus: list[Recu]) -> list[Recu]:
    """Morceaux 0, 1, 2… sans trou, dans l'ordre."""
    prefixe: list[Recu] = []
    for r in sorted(recus, key=lambda r: r.numero):
        if r.numero != len(prefixe):
            break
        prefixe.append(r)
    return prefixe


def planifier_blocs(recus: list[Recu], bloc_s: float, *, fini: bool) -> list[PlanBloc]:
    """Blocs audio déterminés par les morceaux reçus, découpés comme sur l'Edge.

    `fini` : la vidéo est terminée (`PUT …/fin` reçu) et tous les morceaux reçus forment le
    préfixe ; le dernier bloc, plus court, est alors déterminé lui aussi.
    """
    prefixe = prefixe_contigu(recus)
    fini = fini and len(prefixe) == len(recus)
    reprises: list[list[Recu]] = []
    for r in prefixe:
        if not reprises or r.reprise != reprises[-1][0].reprise:
            reprises.append([])
        reprises[-1].append(r)
    plans: list[PlanBloc] = []
    for i, groupe in enumerate(reprises):
        close = i < len(reprises) - 1 or fini  # la reprise ne grandira plus
        debut_reprise, fin_reprise = groupe[0].debut_s, groupe[-1].fin_s
        k = 0
        while (debut := debut_reprise + k * bloc_s) < fin_reprise - EPS:
            complet = debut + bloc_s <= fin_reprise + EPS
            if not complet and not close:
                return plans
            duree = bloc_s if complet else fin_reprise - debut
            couvrants = tuple(r for r in groupe
                              if r.debut_s < debut + duree - EPS and r.fin_s > debut + EPS)
            plans.append(PlanBloc(len(plans), groupe[0].reprise, round(debut, 3),
                                  round(duree, 3), couvrants))
            k += 1
    return plans


def commande_transcodage(ffmpeg: str, morceau: Path, variante: str, debut_s: float,
                         sortie: Path) -> list[str]:
    """ffmpeg : un morceau de l'original → un segment MPEG-TS de la variante."""
    plafond = PLAFONDS_KBITS[variante]
    return [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(morceau),
        "-map", "0:v:0", "-map", "0:a:0?",
        "-vf", f"scale=-2:{HAUTEURS[variante]}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-maxrate", f"{plafond}k", "-bufsize", f"{2 * plafond}k",
        "-force_key_frames", f"expr:gte(t,n_forced*{IMAGE_CLE_S})", "-sc_threshold", "0",
        "-c:a", "aac", "-b:a", "96k", "-ac", "2",
        "-output_ts_offset", f"{debut_s:.3f}",  # même horloge que les segments de l'Edge
        "-f", "mpegts", str(sortie),
    ]


def commande_bloc(ffmpeg: str, morceaux: list[Path], decalage_s: float, duree_s: float,
                  sortie: Path) -> list[str]:
    """ffmpeg : morceaux de l'original → bloc audio WAV 16 kHz mono (comme sur l'Edge)."""
    return [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", "concat:" + "|".join(str(m) for m in morceaux),
        "-ss", f"{decalage_s:.3f}", "-t", f"{duree_s:.3f}",
        "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(FREQUENCE), "-c:a", "pcm_s16le",
        "-f", "wav", str(sortie),
    ]


def lancer(cmd: list[str]) -> None:
    """Lance ffmpeg ; RuntimeError avec la fin de sa sortie d'erreur en cas d'échec."""
    fini = subprocess.run(cmd, capture_output=True, timeout=600)  # noqa: S603
    if fini.returncode != 0:
        raise RuntimeError(f"ffmpeg : {fini.stderr.decode(errors='replace')[-500:]}")


class CloudOnly:
    """Traitement du worker pour le type `cloud-only`."""

    def __init__(self, reserve: ConnectionPool, stockage: Stockage, depot: DepotTravail, *,
                 ffmpeg: str = "ffmpeg", avance_substitution: int = 2) -> None:
        self.reserve = reserve
        self.avance_substitution = avance_substitution
        self.stockage = stockage
        self.depot = depot
        self.ffmpeg = ffmpeg

    def _chemin(self, relatif: str) -> Path:
        racine = self.depot.racine.resolve()
        chemin = (racine / relatif).resolve()
        if not chemin.is_relative_to(racine):
            raise ValueError(f"chemin hors du volume de travail : {relatif}")
        return chemin

    def _video(self, conn: Connection, m: Morceau | Fin) -> dict[str, Any]:
        ligne = conn.execute(
            "SELECT id, variantes, audio, bloc_audio_s, traitement, fin_dernier_segment"
            " FROM videos WHERE node = %s AND video = %s", (m.node, m.video)).fetchone()
        if ligne is None:
            raise LookupError(f"{m.node}/{m.video} inconnue au Cloud")
        return ligne

    def _publier(self, m: Morceau, variante: str, source: Path) -> bool:
        """Transcode et publie le segment de la variante ; False s'il l'était déjà."""
        with self.reserve.connection() as conn:
            if sha_segment(conn, self._video(conn, m)["id"], variante, m.numero) is not None:
                return False
        with tempfile.TemporaryDirectory() as dossier:
            sortie = Path(dossier) / "seg.ts"
            lancer(commande_transcodage(self.ffmpeg, source, variante, m.debut_s, sortie))
            corps = sortie.read_bytes()
        entetes = EntetesSegment(hashlib.sha256(corps).hexdigest(), m.duree_s, m.debut_s,
                                 m.reprise, utc_now())
        with self.reserve.connection() as conn, conn.transaction():
            ligne = verrouiller_video(conn, m.node, m.video)
            if sha_segment(conn, ligne["id"], variante, m.numero) is not None:
                return False  # publié entre-temps par un autre worker
            publier_segment(conn, self.stockage, ligne, m.node, m.video, variante, m.numero,
                            corps, entetes, avance=self.avance_substitution)
        return True

    def _blocs(self, m: Morceau | Fin, video: dict[str, Any]) -> list[int]:
        """Extrait et met en file les blocs audio déterminés qui ne le sont pas encore."""
        with self.reserve.connection() as conn:
            recus = [Recu(r["numero"], r["reprise"], r["debut_s"], r["duree_s"])
                     for r in conn.execute(
                         "SELECT numero, reprise, debut_s, duree_s FROM recus"
                         " WHERE video_id = %s AND variante = 'original'", (video["id"],))]
            plans = planifier_blocs(recus, float(video["bloc_audio_s"]),
                                    fini=video["fin_dernier_segment"] is not None)
            deja = {r["cle"] for r in conn.execute(
                "SELECT cle FROM travaux WHERE type = %s AND video_id = %s",
                (TYPE_RETRANSCRIPTION, video["id"]))}
        enfiles = []
        for plan in plans:
            if cle(m.node, m.video, plan.bloc) in deja:
                continue
            relatif = self.depot.relatif_bloc(m.node, m.video, plan.bloc)
            sources = [self._chemin(str(self.depot.relatif(m.node, m.video, "original",
                                                           r.numero)))
                       for r in plan.morceaux]
            sortie = self.depot.racine / relatif
            sortie.parent.mkdir(parents=True, exist_ok=True)
            tmp = sortie.with_name(sortie.name + ".tmp")
            lancer(commande_bloc(self.ffmpeg, sources, plan.debut_s - plan.morceaux[0].debut_s,
                                 plan.duree_s, tmp))
            tmp.replace(sortie)
            bloc = Bloc(node=m.node, video=m.video, bloc=plan.bloc, reprise=plan.reprise,
                        debut_s=plan.debut_s, duree_s=plan.duree_s, chemin=str(relatif))
            with self.reserve.connection() as conn:
                if enfiler_retranscription(conn, video["id"], bloc) is not None:
                    enfiles.append(plan.bloc)
        return enfiles

    def __call__(self, travail: Travail) -> dict[str, Any]:
        m: Morceau | Fin = (Fin if "fin" in travail.donnees else Morceau).model_validate(
            travail.donnees)
        with self.reserve.connection() as conn:
            video = self._video(conn, m)
        if video["traitement"] != "cloud":
            raise ValueError(f"{m.node}/{m.video} n'est pas en traitement cloud")
        publies: list[str] = []
        if isinstance(m, Morceau):
            source = self._chemin(m.chemin)
            publies = [v for v in video["variantes"] if self._publier(m, v, source)]
        blocs = self._blocs(m, video) if video["audio"] else []
        log.info("morceau traité" if isinstance(m, Morceau) else "fin traitée",
                 extra={"event": travail.cle, "node": m.node, "video": m.video,
                        "publies": publies, "blocs": blocs})
        return {"publies": publies, "blocs": blocs}

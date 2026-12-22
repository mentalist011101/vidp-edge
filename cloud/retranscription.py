"""Retranscription au Cloud (D7 révisé, S3-1) : version finale des sous-titres de chaque bloc.

Le Cloud retranscrit tous les blocs audio avec un modèle plus gros que celui de l'Edge
(large-v3-turbo retenu par S0-1 ter ; le déploiement en pire cas est le débat #58). Le
brouillon de l'Edge reste affiché tant que la version finale n'est pas là (F5).

Un travail `retranscription` désigne un bloc audio déjà déposé dans le volume de travail du
Cloud (`CLOUD_TRAVAIL_DIR`) ; `donnees` donne son chemin relatif et sa place dans la vidéo.
Le traitement est idempotent : si la version finale du bloc existe déjà, il ne refait rien ;
sinon il l'inscrit par sa clé (vidéo, bloc, `finale`), comme un PUT de F4.

Réglages de D7 pour le Cloud : faisceau 5, langue choisie entre `fr` et `en`, VAD,
`condition_on_previous_text=False`, sans noms propres, int8 sur CPU.
"""

from __future__ import annotations

import logging
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from psycopg import Connection
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, ConfigDict, Field

from cloud.reception import empreinte_json, inserer_sous_titres
from cloud.travaux import Travail, enfiler
from common.contrat import SegmentTexte, SousTitres
from common.ids import EventId
from common.timeutil import utc_now

log = logging.getLogger("cloud.retranscription")

TYPE = "retranscription"
LANGUES = ("fr", "en")
FREQUENCE = 16000  # Whisper travaille à 16 kHz mono


@dataclass
class Resultat:
    """Ce que le moteur rend pour un bloc ; temps relatifs au début du bloc."""

    voix: bool
    langue: str | None = None
    proba_langue: float | None = None
    # (début, fin, texte, logprob moyen)
    segments: list[tuple[float, float, str, float]] = field(default_factory=list)


class Moteur(Protocol):
    nom: str  # champ `modele` du schéma S

    def transcrire(self, audio: Path) -> Resultat: ...


def decoder(audio: Path):
    """Échantillons float32 à 16 kHz mono, quel que soit le format (Opus, WAV…), par ffmpeg.

    Pas par `faster_whisper.decode_audio` : avec PyAV 19 (version verrouillée), il échoue
    (`av.open` n'accepte plus `metadata_errors`, constaté avec faster-whisper 1.2.1).
    """
    import numpy as np

    sortie = subprocess.run(  # noqa: S603
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(audio), "-map", "0:a:0",  # noqa: S607
         "-ac", "1", "-ar", str(FREQUENCE), "-f", "f32le", "-"],
        capture_output=True, check=True, timeout=120,
    ).stdout
    return np.frombuffer(sortie, dtype="<f4")


class MoteurWhisper:
    """faster-whisper, modèle chargé au premier bloc qui contient de la voix."""

    def __init__(self, modele: str = "large-v3-turbo", dossier_modeles: Path | None = None,
                 threads: int = 0, faisceau: int = 5) -> None:
        self.nom = modele
        self._dossier = dossier_modeles
        self._threads = threads
        self._faisceau = faisceau
        self._whisper = None

    def chemin_local(self) -> Path | None:
        """Modèle inclus dans l'image (D6) : <dossier>/<nom>/model.bin, sinon None."""
        if self._dossier and (self._dossier / self.nom / "model.bin").is_file():
            return self._dossier / self.nom
        return None

    def charger(self) -> None:
        """Charge le modèle tout de suite (vérification de l'image, S5-2) ; sinon au premier
        bloc qui contient de la voix."""
        self._modele()

    def _modele(self):
        if self._whisper is None:
            from faster_whisper import WhisperModel

            debut = time.perf_counter()
            local = self.chemin_local()
            self._whisper = WhisperModel(
                str(local) if local else self.nom, device="cpu", compute_type="int8",
                cpu_threads=self._threads,
                download_root=None if local or not self._dossier else str(self._dossier),
            )
            log.info("modèle chargé", extra={
                "modele": self.nom, "inclus": local is not None,
                "duree_s": round(time.perf_counter() - debut, 1)})
        return self._whisper

    def transcrire(self, audio: Path) -> Resultat:
        from faster_whisper.vad import get_speech_timestamps

        echantillons = decoder(audio)
        if not len(echantillons) or not get_speech_timestamps(echantillons):
            return Resultat(voix=False)
        whisper = self._modele()
        _, _, probas = whisper.detect_language(echantillons, vad_filter=True)
        par_langue = dict(probas)
        langue = max(LANGUES, key=lambda code: par_langue.get(code, 0.0))
        segments, _ = whisper.transcribe(
            echantillons, language=langue, beam_size=self._faisceau, vad_filter=True,
            condition_on_previous_text=False,
        )
        textes = [(s.start, s.end, s.text.strip(), s.avg_logprob) for s in segments]
        textes = [t for t in textes if t[2]]
        return Resultat(voix=bool(textes), langue=langue,
                        proba_langue=round(par_langue.get(langue, 0.0), 3), segments=textes)


class Bloc(BaseModel):
    """`donnees` d'un travail de retranscription : le bloc audio et sa place dans la vidéo."""

    model_config = ConfigDict(extra="forbid")

    node: str
    video: str
    bloc: int = Field(ge=0)
    reprise: int = Field(ge=0)
    debut_s: float = Field(ge=0)
    duree_s: float = Field(ge=0)
    chemin: str  # relatif au volume de travail du Cloud


def cle(node: str, video: str, bloc: int) -> str:
    """Clé du travail : celle du bloc Opus reçu (D3, contrat F4), edge-a/<video>/<bloc>/opus."""
    return EventId(node, video, bloc, "opus").key()


def enfiler_retranscription(conn: Connection, video_id: int, bloc: Bloc, *,
                            priorite: int = 0) -> int | None:
    """Demande la version finale d'un bloc ; None si elle est déjà demandée."""
    return enfiler(conn, TYPE, cle(bloc.node, bloc.video, bloc.bloc),
                   donnees=bloc.model_dump(), video_id=video_id, priorite=priorite)


def sous_titres(bloc: Bloc, resultat: Resultat, *, modele: str, calcul_s: float) -> SousTitres:
    """Schéma S de la version finale ; temps ramenés à la vidéo (début du bloc ajouté)."""
    return SousTitres(
        node=bloc.node, video=bloc.video, bloc=bloc.bloc, reprise=bloc.reprise,
        debut_s=bloc.debut_s, duree_s=bloc.duree_s, version="finale", modele=modele,
        voix=resultat.voix, langue=resultat.langue if resultat.voix else None,
        proba_langue=resultat.proba_langue if resultat.voix else None,
        segments=[SegmentTexte(debut_s=round(bloc.debut_s + debut, 3),
                               fin_s=round(bloc.debut_s + fin, 3), texte=texte,
                               logprob=round(logprob, 4))
                  for debut, fin, texte, logprob in resultat.segments],
        produit=utc_now(), calcul_s=round(calcul_s, 3),
    )


class Retranscription:
    """Traitement du worker pour le type `retranscription`."""

    def __init__(self, reserve: ConnectionPool, moteur: Moteur, dossier_travail: Path) -> None:
        self.reserve = reserve
        self.moteur = moteur
        self.dossier_travail = dossier_travail

    def _video_id(self, conn: Connection, bloc: Bloc) -> int:
        ligne = conn.execute("SELECT id FROM videos WHERE node = %s AND video = %s",
                             (bloc.node, bloc.video)).fetchone()
        if ligne is None:
            raise LookupError(f"{bloc.node}/{bloc.video} inconnue au Cloud")
        return ligne["id"]

    def __call__(self, travail: Travail) -> dict[str, Any]:
        bloc = Bloc.model_validate(travail.donnees)
        with self.reserve.connection() as conn:
            video_id = self._video_id(conn, bloc)
            deja = conn.execute(
                "SELECT 1 FROM sous_titres WHERE video_id = %s AND bloc = %s"
                " AND version = 'finale'", (video_id, bloc.bloc)).fetchone()
        if deja:
            return {"deja_fait": True}
        chemin = (self.dossier_travail / bloc.chemin).resolve()
        if not chemin.is_relative_to(self.dossier_travail.resolve()):
            raise ValueError(f"chemin hors du volume de travail : {bloc.chemin}")
        debut = time.perf_counter()
        resultat = self.moteur.transcrire(chemin)
        calcul_s = time.perf_counter() - debut
        st = sous_titres(bloc, resultat, modele=self.moteur.nom, calcul_s=calcul_s)
        with self.reserve.connection() as conn:
            inscrit = inserer_sous_titres(conn, video_id, st, empreinte_json(st))
        log.info("version finale inscrite" if inscrit else "version finale déjà inscrite",
                 extra={**EventId(bloc.node, bloc.video, bloc.bloc, "st").log_fields(),
                        "modele": st.modele, "voix": st.voix, "langue": st.langue,
                        "repliques": len(st.segments), "calcul_s": st.calcul_s,
                        "duree_bloc_s": bloc.duree_s})
        return {"voix": st.voix, "langue": st.langue, "repliques": len(st.segments),
                "calcul_s": st.calcul_s, "modele": st.modele, "inscrit": inscrit}

"""Transcripteur de l'Edge (B3, tâche S1-3) : sous-titres brouillons des blocs audio de 30 s.

Entrée : les descripteurs `audio` que le découpeur dépose dans a-transcrire/.
Pour chaque bloc, dans l'ordre où ils ont été produits :
1. détection de voix (VAD Silero, livrée avec faster-whisper) ; sans voix, pas de Whisper ;
2. langue choisie entre `fr` et `en` par Whisper ;
3. transcription faster-whisper `small` (D7 révisé : faisceau 1, VAD,
   condition_on_previous_text=False, sans noms propres, repli de température par défaut) ;
4. écriture atomique de videos/<video>/st/blk_NNNNNN.json (schéma S, docs/INTERFACES.md §6),
   temps ramenés à la vidéo (le `debut_s` du bloc est ajouté) ;
5. dépôt du descripteur `st` dans a-envoyer/, puis déplacement du descripteur `audio` dans
   transcrit/ (le découpeur y regarde aussi, pour ne pas republier un bloc déjà traité).

Reprise après un arrêt : un bloc dont le descripteur `st` existe déjà (a-envoyer/ ou envoye/)
n'est pas retranscrit ; son descripteur `audio` est seulement rangé. Le Cloud ne reçoit donc
jamais deux sous-titres différents pour la même clé.

Le moteur de transcription est injecté : les tests utilisent un faux moteur, et le vrai
(MoteurWhisper) ne charge le modèle qu'au premier bloc qui contient de la voix.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from common.contrat import Descripteur, SegmentTexte, SousTitres
from common.fichiers import ecrire_json, sha256
from common.ids import EventId
from common.timeutil import utc_now

log = logging.getLogger("edge.transcripteur")

LANGUES = ("fr", "en")
FILES_ENVOI = ("a-envoyer", "envoye")


@dataclass
class Resultat:
    """Ce que le moteur rend pour un bloc ; temps relatifs au début du bloc."""

    voix: bool
    langue: str | None = None
    proba_langue: float | None = None
    segments: list[tuple[float, float, str, float]] = field(default_factory=list)
    # Pour les journaux seulement (hors schéma S) : pourquoi un bloc a, ou n'a pas, de texte.
    diagnostic: dict[str, object] = field(default_factory=dict, compare=False)


class Moteur(Protocol):
    nom: str  # champ `modele` du schéma S

    def transcrire(self, wav: Path) -> Resultat: ...


def lire_wav(chemin: Path):
    """Échantillons float32 d'un bloc WAV PCM 16 kHz mono 16 bits (format fixé par le contrat).

    Lu directement plutôt que par le décodeur de faster-whisper (PyAV) : pas de conversion à
    faire, et une dépendance de moins à garder compatible.
    """
    import numpy as np

    with wave.open(str(chemin), "rb") as f:
        if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (16000, 1, 2):
            raise ValueError(f"{chemin.name} : attendu WAV 16 kHz mono 16 bits")
        brut = f.readframes(f.getnframes())
    return np.frombuffer(brut, dtype="<i2").astype(np.float32) / 32768.0


class _RelevesWhisper(logging.Handler):
    """Compte les décisions que faster-whisper ne signale que dans son journal de débogage.

    - rejets_compression / rejets_logprob : une passe de décodage refusée (texte trop répétitif,
      ou probabilité moyenne sous -1) ; chaque refus relance le décodage à une température plus
      haute, avec 5 hypothèses par passe (best_of) : c'est le chemin coûteux ;
    - fenetres_ecartees : fenêtre de 30 s jetée par le filtre « pas de parole »
      (no_speech_prob > 0,6 et probabilité moyenne < -1) ; son texte n'est jamais rendu.
    """

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.compte = {"rejets_compression": 0, "rejets_logprob": 0, "fenetres_ecartees": 0}

    def emit(self, record: logging.LogRecord) -> None:
        modele = str(record.msg)
        if modele.startswith("Compression ratio threshold is not met"):
            self.compte["rejets_compression"] += 1
        elif modele.startswith("Log probability threshold is not met"):
            self.compte["rejets_logprob"] += 1
        elif modele.startswith("No speech threshold is met"):
            self.compte["fenetres_ecartees"] += 1

    def __enter__(self) -> _RelevesWhisper:
        journal = logging.getLogger("faster_whisper")
        self._avant = (journal.level, journal.propagate)
        # Le débogage reste local : rien n'en part vers les journaux du service.
        journal.setLevel(logging.DEBUG)
        journal.propagate = False
        journal.addHandler(self)
        return self

    def __exit__(self, *_: object) -> None:
        journal = logging.getLogger("faster_whisper")
        journal.removeHandler(self)
        journal.setLevel(self._avant[0])
        journal.propagate = self._avant[1]


class MoteurWhisper:
    """faster-whisper, modèle chargé à la demande (premier bloc avec de la voix)."""

    def __init__(
        self, modele: str = "small", dossier_modeles: Path | None = None, threads: int = 0,
    ) -> None:
        self.nom = modele
        self._dossier = dossier_modeles
        self._threads = threads
        self._whisper = None

    def chemin_local(self) -> Path | None:
        """Modèle inclus dans l'image (D6) : <dossier>/<nom>/model.bin, sinon None."""
        if self._dossier and (self._dossier / self.nom / "model.bin").is_file():
            return self._dossier / self.nom
        return None

    def _modele(self):
        if self._whisper is None:
            from faster_whisper import WhisperModel

            debut = time.perf_counter()
            local = self.chemin_local()
            # Sans modèle local (essai hors de l'image), faster-whisper le télécharge depuis
            # Hugging Face dans le dossier ; dans l'image, HF_HUB_OFFLINE=1 l'interdit.
            self._whisper = WhisperModel(
                str(local) if local else self.nom, device="cpu", compute_type="int8",
                cpu_threads=self._threads,
                download_root=None if local or not self._dossier else str(self._dossier),
            )
            log.info("modèle chargé", extra={
                "modele": self.nom, "inclus": local is not None,
                "duree_s": round(time.perf_counter() - debut, 1)})
        return self._whisper

    def transcrire(self, wav: Path) -> Resultat:
        from faster_whisper.vad import get_speech_timestamps

        audio = lire_wav(wav)
        parole = get_speech_timestamps(audio) if len(audio) else []
        parole_s = round(sum(p["end"] - p["start"] for p in parole) / 16000, 1)
        if not parole:
            return Resultat(voix=False, diagnostic={"parole_s": parole_s})
        whisper = self._modele()
        with _RelevesWhisper() as releves:
            _, _, probas = whisper.detect_language(audio, vad_filter=True)
            par_langue = dict(probas)
            langue = max(LANGUES, key=lambda code: par_langue.get(code, 0.0))
            segments, _ = whisper.transcribe(
                audio, language=langue, beam_size=1, vad_filter=True,
                condition_on_previous_text=False,
            )
            bruts = list(segments)  # le décodage a lieu ici (générateur paresseux)
        textes = [(s.start, s.end, s.text.strip(), s.avg_logprob) for s in bruts]
        diagnostic: dict[str, object] = {
            "parole_s": parole_s, "langue_detectee": langue,
            "proba_detectee": round(par_langue.get(langue, 0.0), 3),
            "segments_bruts": len(bruts), **releves.compte,
        }
        if bruts:
            diagnostic["temperature_max"] = max(s.temperature or 0.0 for s in bruts)
            diagnostic["no_speech_max"] = round(max(s.no_speech_prob for s in bruts), 3)
            diagnostic["logprob_min"] = round(min(s.avg_logprob for s in bruts), 3)
        return Resultat(
            voix=bool(textes), langue=langue,
            proba_langue=round(par_langue.get(langue, 0.0), 3),
            segments=[t for t in textes if t[2]], diagnostic=diagnostic,
        )


@dataclass(frozen=True)
class ConfigTranscripteur:
    racine: Path  # EDGE_BUFFER_DIR
    scrutation_s: float = 0.5


class Transcripteur:
    """Vide a-transcrire/ bloc par bloc."""

    def __init__(self, cfg: ConfigTranscripteur, moteur: Moteur) -> None:
        self.cfg = cfg
        self.moteur = moteur
        self._en_echec: set[str] = set()  # descripteurs illisibles, ignorés jusqu'au redémarrage
        for nom in ("a-transcrire", "transcrit", *FILES_ENVOI):
            (cfg.racine / nom).mkdir(parents=True, exist_ok=True)

    def a_traiter(self) -> list[Path]:
        """Descripteurs en attente, du plus ancien au plus récent."""
        chemins = [p for p in (self.cfg.racine / "a-transcrire").glob("*.json")
                   if p.name not in self._en_echec]

        def produit(p: Path) -> tuple[str, str]:
            try:
                return json.loads(p.read_text()).get("produit", ""), p.name
            except (OSError, ValueError):
                return "", p.name

        return sorted(chemins, key=produit)

    def _ranger(self, chemin: Path) -> None:
        shutil.move(chemin, self.cfg.racine / "transcrit" / chemin.name)

    def traiter(self, chemin: Path) -> SousTitres | None:
        """Transcrit un bloc ; renvoie ses sous-titres, ou None s'il était déjà traité."""
        audio = Descripteur.model_validate_json(chemin.read_text())
        if audio.type != "audio" or audio.numero is None or audio.reprise is None:
            raise ValueError(f"descripteur inattendu dans a-transcrire : {audio.cle}")
        cle = EventId(audio.node, audio.video, audio.numero, "st").key()
        nom_st = cle.replace("/", "__") + ".json"
        if any((self.cfg.racine / file / nom_st).exists() for file in FILES_ENVOI):
            self._ranger(chemin)
            return None

        debut_bloc = audio.debut_s or 0.0
        debut = time.perf_counter()
        resultat = self.moteur.transcrire(self.cfg.racine / audio.fichier)
        calcul_s = round(time.perf_counter() - debut, 3)

        st = SousTitres(
            node=audio.node, video=audio.video, bloc=audio.numero, reprise=audio.reprise,
            debut_s=debut_bloc, duree_s=audio.duree_s or 0.0, version="brouillon",
            modele=self.moteur.nom, voix=resultat.voix,
            langue=resultat.langue if resultat.voix else None,
            proba_langue=resultat.proba_langue if resultat.voix else None,
            segments=[
                SegmentTexte(debut_s=round(debut_bloc + d, 3), fin_s=round(debut_bloc + f, 3),
                             texte=texte, logprob=round(logprob, 3))
                for d, f, texte, logprob in resultat.segments
            ],
            produit=utc_now(), calcul_s=calcul_s,
        )
        fichier = (self.cfg.racine / "videos" / audio.video / "st"
                   / f"blk_{audio.numero:06d}.json")
        ecrire_json(fichier, st)
        descripteur = Descripteur(
            type="st", cle=cle, node=audio.node, video=audio.video, numero=audio.numero,
            variante="st", reprise=audio.reprise,
            fichier=fichier.relative_to(self.cfg.racine).as_posix(),
            octets=fichier.stat().st_size, sha256=sha256(fichier),
            debut_s=audio.debut_s, duree_s=audio.duree_s, produit=utc_now(),
        )
        ecrire_json(self.cfg.racine / "a-envoyer" / nom_st, descripteur)
        self._ranger(chemin)
        log.info("bloc transcrit", extra={
            **descripteur.event_id().log_fields(), "voix": st.voix, "langue": st.langue,
            "segments": len(st.segments), "calcul_s": calcul_s, **resultat.diagnostic,
        })
        return st

    def executer(self, arret: threading.Event) -> None:
        """Boucle du bloc : traite ce qui attend, puis scrute a-transcrire/."""
        while not arret.is_set():
            chemins = self.a_traiter()
            for chemin in chemins:
                if arret.is_set():
                    return
                try:
                    self.traiter(chemin)
                except (OSError, ValueError) as erreur:
                    self._en_echec.add(chemin.name)
                    log.error("bloc ignoré", extra={"descripteur": chemin.name,
                                                    "erreur": str(erreur)})
            if not chemins:
                arret.wait(self.cfg.scrutation_s)

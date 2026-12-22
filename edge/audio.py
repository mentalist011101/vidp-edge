"""Audio des blocs en Opus pour la retranscription au Cloud (S3-1 b, issue #116).

Le Cloud retranscrit tous les blocs avec son modèle final (D7 révisé) : il lui faut l'audio de
chaque bloc. Le WAV de 16 kHz que le découpeur produit pour Whisper pèse ≈ 256 kbit/s ; on envoie
à la place de l'Opus dans un conteneur Ogg, 24 kbit/s, mono (contrat de l'agent D, #20, validé par
Luciano le 2026-12-22).

Entrée : les descripteurs `audio` (variante `audio`, le WAV) déposés par le découpeur dans
a-transcrire/, puis rangés par le transcripteur dans transcrit/. Ce bloc les lit dans les deux
dossiers sans les déplacer : il ne dépend pas du transcripteur, et l'audio part aussi quand le
brouillon est abandonné, quand le transcripteur est désactivé, ou quand le flux est déporté.

Pour chaque bloc, du plus ancien au plus récent :
1. ffmpeg encode le WAV en videos/<video>/audio/blk_NNNNNN.opus, d'abord sous un nom `.tmp`,
   puis renommé (D4) ;
2. le descripteur (type `audio`, variante `opus`) est déposé dans a-envoyer/, où l'envoyeur le
   prend : ordre vidéo → sous-titres → 360p → audio → 480p.

Reprise après un arrêt : un bloc dont le descripteur `opus` existe déjà (a-envoyer/ ou envoye/)
n'est pas réencodé ; un `.tmp` laissé par un arrêt brutal est réécrit au tour suivant.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from common.contrat import Descripteur
from common.fichiers import ecrire_json, sha256
from common.ids import EventId
from common.timeutil import utc_now
from edge import metriques

log = logging.getLogger("edge.audio")

ENTREES = ("a-transcrire", "transcrit")
FILES_ENVOI = ("a-envoyer", "envoye")


@dataclass(frozen=True)
class ConfigAudio:
    racine: Path  # EDGE_BUFFER_DIR
    ffmpeg: str = "ffmpeg"
    debit_kbits: int = 24  # contrat (#20) : Opus 24 kbit/s, mono
    delai_s: float = 60.0  # durée maximale d'un encodage
    scrutation_s: float = 1.0


def commande_opus(ffmpeg: str, wav: Path, sortie: Path, debit_kbits: int) -> list[str]:
    """ffmpeg : WAV → Opus mono dans un conteneur Ogg, au débit visé."""
    return [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav),
            "-map", "0:a:0", "-ac", "1", "-c:a", "libopus", "-b:a", f"{debit_kbits}k",
            "-application", "voip", "-f", "ogg", str(sortie)]


class EncodeurAudio:
    def __init__(self, cfg: ConfigAudio) -> None:
        self.cfg = cfg
        self._en_echec: set[str] = set()  # blocs ratés, ignorés jusqu'au redémarrage
        for nom in (*ENTREES, *FILES_ENVOI):
            (cfg.racine / nom).mkdir(parents=True, exist_ok=True)

    def _deja_fait(self, nom: str) -> bool:
        return any((self.cfg.racine / file / nom).exists() for file in FILES_ENVOI)

    def a_encoder(self) -> list[Descripteur]:
        """Blocs WAV dont l'Opus n'est pas encore publié, du plus ancien au plus récent."""
        blocs: dict[str, Descripteur] = {}
        for dossier in ENTREES:
            for chemin in (self.cfg.racine / dossier).glob("*.json"):
                try:
                    d = Descripteur.model_validate_json(chemin.read_bytes())
                except (OSError, ValueError):
                    continue  # en cours de déplacement par le transcripteur, ou illisible
                if d.type != "audio" or d.variante != "audio" or d.cle in blocs:
                    continue
                if d.cle in self._en_echec or self._deja_fait(self.nom_opus(d)):
                    continue
                blocs[d.cle] = d
        return sorted(blocs.values(), key=lambda d: (d.produit, d.video, d.numero or 0))

    @staticmethod
    def nom_opus(wav: Descripteur) -> str:
        return EventId(wav.node, wav.video, wav.numero, "opus").key().replace("/", "__") + ".json"

    def encoder(self, wav: Descripteur) -> Descripteur:
        """Encode un bloc et publie son descripteur ; lève OSError ou ValueError si ça rate."""
        if wav.numero is None or wav.reprise is None:
            raise ValueError(f"bloc audio incomplet : {wav.cle}")
        source = self.cfg.racine / wav.fichier
        if not source.is_file():
            raise ValueError(f"WAV absent : {wav.fichier}")
        sortie = self.cfg.racine / "videos" / wav.video / "audio" / f"blk_{wav.numero:06d}.opus"
        tmp = sortie.with_name(sortie.name + ".tmp")
        sortie.parent.mkdir(parents=True, exist_ok=True)
        try:
            fini = subprocess.run(  # noqa: S603  (arguments construits ici, pas de shell)
                commande_opus(self.cfg.ffmpeg, source, tmp, self.cfg.debit_kbits),
                capture_output=True, timeout=self.cfg.delai_s, check=False)
        except subprocess.TimeoutExpired as erreur:
            tmp.unlink(missing_ok=True)
            raise ValueError(f"encodage trop long (> {self.cfg.delai_s} s)") from erreur
        if fini.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            raise ValueError("ffmpeg : " + fini.stderr.decode(errors="replace").strip()[-300:])
        with open(tmp, "rb") as f:
            os.fsync(f.fileno())
        os.replace(tmp, sortie)
        cle = EventId(wav.node, wav.video, wav.numero, "opus").key()
        d = Descripteur(
            type="audio", cle=cle, node=wav.node, video=wav.video, numero=wav.numero,
            variante="opus", reprise=wav.reprise,
            fichier=sortie.relative_to(self.cfg.racine).as_posix(),
            octets=sortie.stat().st_size, sha256=sha256(sortie),
            debut_s=wav.debut_s, duree_s=wav.duree_s, produit=utc_now(),
        )
        ecrire_json(self.cfg.racine / "a-envoyer" / d.nom_fichier(), d)
        log.info("bloc audio encodé en Opus", extra={
            **d.event_id().log_fields(), "octets": d.octets, "octets_wav": source.stat().st_size})
        return d

    def passe(self, arret: threading.Event | None = None) -> int:
        """Encode tout ce qui attend ; renvoie le nombre de blocs publiés."""
        faits = 0
        for wav in self.a_encoder():
            if arret is not None and arret.is_set():
                break
            try:
                self.encoder(wav)
                faits += 1
                metriques.blocs_opus.labels("encode").inc()
            except (OSError, ValueError) as erreur:
                metriques.blocs_opus.labels("echec").inc()
                self._en_echec.add(wav.cle)
                log.error("bloc audio non encodé", extra={
                    **wav.event_id().log_fields(), "erreur": str(erreur)})
        return faits

    def executer(self, arret: threading.Event) -> None:
        """Boucle du bloc, jusqu'à ce que `arret` soit levé."""
        while not arret.is_set():
            if self.passe(arret) == 0:
                arret.wait(self.cfg.scrutation_s)


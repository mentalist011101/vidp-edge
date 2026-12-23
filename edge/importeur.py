"""Découpe des fichiers importés (suite de S1-1, #113) : un fichier accepté devient une vidéo.

Entrée : les dossiers `acceptes/<id>/` de l'ingestion (edge/ingestion.py), complets dès qu'ils
existent (l'ingestion les renomme une fois `normalise.mp4` et `ingestion.json` écrits).
Pour chacun, du plus ancien au plus récent, un à la fois :
1. un découpeur (edge/decoupeur.py) lit `normalise.mp4` et produit, comme pour le direct, les
   segments 360p et 480p, les blocs audio (transcrits ensuite) et les descripteurs à envoyer ;
2. la vidéo s'appelle `imp-<id>` (même identifiant que l'ingestion : un redémarrage retrouve la
   même vidéo), `mode` = `import`, titre = nom du fichier déposé ;
3. pas de morceaux d'original : l'original d'un import est le fichier déposé, gardé tel quel dans
   `acceptes/<id>/source.<ext>` (volume des imports, hors du buffer plafonné) ;
4. quand ffmpeg finit le fichier (code 0), la vidéo est terminée (`videos/<video>/fin.json`,
   envoyée au Cloud par `PUT …/fin`), puis `decoupe.json` est écrit dans `acceptes/<id>/` : le
   fichier n'est plus repris.

Après un arrêt en cours de fichier, la découpe reprend à la fin du dernier segment publié
(`-ss fin_s`), avec la numérotation continue du découpeur. Le dernier bloc audio de l'arrêt peut
recouvrir le début de la reprise de quelques secondes (bornes des blocs ≠ bornes des segments).

Ralentissement quand le buffer se remplit (D4 : « fichiers importés : ralentir la lecture du
fichier », pas de paliers) : la jauge est celle des paliers (octets en attente d'envoi rapportés
au plafond, lue dans `etat-buffer.json`). Au-dessus de `pause_jauge` (seuil d'entrée du palier
1), ffmpeg est arrêté proprement et aucun import ne démarre ; sous `reprise_jauge` (seuil de
sortie du palier 1), la découpe reprend à la fin du dernier segment publié, comme après un
arrêt. Sur la durée, l'import avance donc au rythme de l'envoi. Une pause ne compte pas comme
un échec. ffmpeg est arrêté plutôt que suspendu (SIGSTOP) : avec `-re`, il rattraperait le temps
de la pause en lisant d'un coup ce qu'il n'a pas lu.

Lecture à vitesse réelle par défaut (`EDGE_IMPORT_TEMPS_REEL`) : un import charge l'Edge comme
une caméra de plus, sans prendre le CPU du direct. Un fichier qui échoue `essais_max` fois de
suite est laissé de côté jusqu'au redémarrage (journal d'erreur ; rien n'est supprimé).
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from common.fichiers import ecrire_json
from common.timeutil import utc_now
from edge import metriques
from edge.buffer import ETAT_BUFFER, nouvelles_videos_refusees
from edge.decoupeur import ConfigDecoupeur, Decoupeur

log = logging.getLogger("edge.importeur")

FAIT = "decoupe.json"
PREFIXE = "imp-"


def jauge_buffer(racine: Path) -> float:
    """Jauge des paliers écrite par l'envoyeur (edge/paliers.py) ; 0 si elle est illisible."""
    try:
        return float(json.loads((racine / ETAT_BUFFER).read_text()).get("jauge", 0.0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


def nom_video(ident: str) -> str:
    """Nom de la vidéo d'un import : `imp-` + identifiant de l'ingestion."""
    return PREFIXE + ident


@dataclass(frozen=True)
class ConfigImporteur:
    imports: Path  # EDGE_IMPORTS_DIR
    buffer: Path  # EDGE_BUFFER_DIR
    node: str
    temps_reel: bool = True  # EDGE_IMPORT_TEMPS_REEL
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    scrutation_s: float = 5.0
    essais_max: int = 5
    attente_s: float = 5.0  # entre deux essais d'un même fichier
    pause_jauge: float = 0.5  # seuil d'entrée du palier 1 (edge/paliers.py)
    reprise_jauge: float = 0.3  # seuil de sortie du palier 1 (hystérésis)

    def __post_init__(self) -> None:
        if not 0 < self.reprise_jauge < self.pause_jauge:
            raise ValueError("seuils de ralentissement des imports incohérents")


class Importeur:
    def __init__(self, cfg: ConfigImporteur) -> None:
        self.cfg = cfg
        self._en_echec: set[str] = set()
        self._en_pause = False
        (cfg.imports / "acceptes").mkdir(parents=True, exist_ok=True)

    def a_decouper(self) -> list[Path]:
        """Fichiers acceptés pas encore découpés, du plus ancien au plus récent."""
        dossiers = [d for d in (self.cfg.imports / "acceptes").iterdir()
                    if d.is_dir() and d.name not in self._en_echec
                    and (d / "ingestion.json").is_file() and (d / "normalise.mp4").is_file()
                    and not (d / FAIT).exists()]
        return sorted(dossiers, key=lambda d: ((d / "ingestion.json").stat().st_mtime, d.name))

    def en_pause(self) -> bool:
        """Vrai tant que le buffer est trop plein pour produire (hystérésis sur la jauge)."""
        jauge = jauge_buffer(self.cfg.buffer)
        if not self._en_pause and jauge >= self.cfg.pause_jauge:
            self._en_pause = True
            metriques.imports_pauses.inc()
            log.warning("buffer chargé : imports en pause", extra={"jauge": jauge})
        elif self._en_pause and jauge <= self.cfg.reprise_jauge:
            self._en_pause = False
            log.info("buffer allégé : imports repris", extra={"jauge": jauge})
        return self._en_pause

    def attendre_le_buffer(self, arret: threading.Event) -> None:
        while self.en_pause() and not arret.is_set():
            arret.wait(self.cfg.scrutation_s)

    def decoupeur(self, dossier: Path) -> Decoupeur:
        info = json.loads((dossier / "ingestion.json").read_text())
        video = nom_video(info["id"])
        return Decoupeur(ConfigDecoupeur(
            node=self.cfg.node, flux=video, titre=info["depot"]["nom"],
            source=str(dossier / "normalise.mp4"), racine=self.cfg.buffer,
            temps_reel=self.cfg.temps_reel, ffmpeg=self.cfg.ffmpeg, ffprobe=self.cfg.ffprobe,
            mode="import", video=video, original=False,
        ))

    def decouper(self, dossier: Path, arret: threading.Event) -> bool:
        """Découpe un fichier jusqu'au bout ; renvoie vrai s'il est terminé."""
        decoupeur = self.decoupeur(dossier)
        echecs = 0
        while not arret.is_set():
            self.attendre_le_buffer(arret)
            if arret.is_set():
                return False
            interrompu = False

            def interrompre() -> bool:
                nonlocal interrompu
                interrompu = interrompu or self.en_pause()
                return interrompu

            code = decoupeur.executer_reprise(arret, interrompre)
            if arret.is_set():
                return False
            if interrompu:  # arrêt voulu, quel que soit le code de ffmpeg : reprise à fin_s
                continue
            if code == 0:
                assert decoupeur.video is not None  # noqa: S101
                decoupeur.terminer()  # fin.json, envoyée au Cloud (PUT …/fin) ; avant FAIT
                ecrire_json(dossier / FAIT, {
                    "schema": 1, "video": decoupeur.video.video, "termine": utc_now(),
                    "fin_s": decoupeur.etat.fin_s, "reprises": len(decoupeur.etat.reprises),
                    "segments": decoupeur.etat.prochain_segment,
                    "blocs": decoupeur.etat.prochain_bloc,
                })
                metriques.imports_decoupes.inc()
                log.info("import découpé", extra={
                    "video": decoupeur.video.video, "fin_s": decoupeur.etat.fin_s,
                    "segments": decoupeur.etat.prochain_segment})
                return True
            # Espace des originaux plein (D4) : refus passager, on attend sans compter d'échec.
            if not nouvelles_videos_refusees(self.cfg.buffer):
                echecs += 1
            if echecs >= self.cfg.essais_max:
                self._en_echec.add(dossier.name)
                log.error("import laissé de côté jusqu'au redémarrage", extra={
                    "import": dossier.name, "code": code, "essais": echecs})
                return False
            arret.wait(self.cfg.attente_s)
        return False

    def executer(self, arret: threading.Event) -> None:
        while not arret.is_set():
            dossiers = self.a_decouper()
            for dossier in dossiers:
                if arret.is_set():
                    return
                self.decouper(dossier, arret)
            if not dossiers:
                arret.wait(self.cfg.scrutation_s)

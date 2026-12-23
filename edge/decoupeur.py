"""Découpeur de l'Edge (B2, tâche S1-2) : un seul ffmpeg, trois sorties (S1-a), plus l'original.

Entrée : la caméra simulée (RTSP par TCP), un fichier vidéo, ou une mire de test.
Sorties dans le volume de l'Edge (docs/INTERFACES.md, section 5) :
- segments HLS de 6 s en 360p et 480p, image clé toutes les 2 s, débit plafonné (S0-4) ;
- blocs audio WAV 16 kHz mono de 30 s ;
- l'original (D1, D4 ; décision du 2026-12-16), recopié sans réencodage en morceaux d'environ
  6 s : videos/<video>/original/orig_*.ts ;
- un descripteur JSON par élément terminé : a-envoyer/ (vidéo, segments), a-transcrire/ (audio)
  et originaux/ (morceaux de l'original, jamais envoyés ; le buffer s'en sert, S2-3).

Numérotation (D3, décision du 2026-12-11) : une coupure de la caméra ne crée pas de nouvelle
vidéo. Les numéros de segments, de blocs et de morceaux d'original continuent d'une reprise à
l'autre ; ils sont gardés dans etat.json et passés à ffmpeg par -start_number et
-segment_start_number. Chaque démarrage
de ffmpeg ouvre une reprise. ffmpeg est relancé automatiquement quand il s'arrête.

Fichiers internes au découpeur :
- flux/<flux>.json : vidéo en cours du flux, pour reprendre la même vidéo après un redémarrage ;
- videos/<video>/<variante>/index-rN.m3u8, audio/blocs-rN.csv, original/morceaux-rN.csv : listes
  tenues par ffmpeg pour la reprise N (un élément est terminé quand il y apparaît ; bornes depuis
  le début de la reprise) ;
- videos/<video>/ffmpeg-rN.log : erreurs de ffmpeg pour la reprise N ;
- videos/<video>/fin.json : vidéo terminée (source finie, ffmpeg sorti sans erreur), corps du
  `PUT …/fin` : {"dernier_segment", "fin"}. Écrit une fois, renvoyé tel quel (idempotence).

Le découpeur, le transcripteur et l'envoyeur tournent dans le même conteneur (décision du
2026-12-11) mais ne communiquent que par ces fichiers.
"""

from __future__ import annotations

import json
import logging
import re
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from common.contrat import IDENT, Descripteur, EtatDecoupeur, Reprise, VideoMeta
from common.fichiers import ecrire_json, sha256
from common.ids import EventId
from common.timeutil import format_utc, utc_now
from edge import metriques
from edge.buffer import nouvelles_videos_refusees

log = logging.getLogger("edge.decoupeur")

PLAFONDS_KBITS = {"360p": 800, "480p": 1500}  # débit vidéo maximal par variante (S0-4)
SEGMENT_S = 6
IMAGE_CLE_S = 2
BLOC_AUDIO_S = 30
# Caméra muette (coupure réseau sans fermeture de la connexion TCP) : sans délai, ffmpeg attend
# sans fin ; avec lui, il s'arrête au bout de ce temps et le découpeur ouvre une reprise.
SILENCE_SOURCE_S = 10
# Segments 480p d'avance sur l'original au-delà desquels sa sortie est jugée en panne.
RETARD_ORIGINAL_MAX = 3
# Files où un descripteur publié peut se trouver ; transcrit/ : blocs audio déjà traités par B3 ;
# originaux/ : morceaux de l'original.
FILES = ("a-envoyer", "a-transcrire", "envoye", "transcrit", "originaux")
FIN = "fin.json"  # dans videos/<video>/ : vidéo terminée

_EXTINF = re.compile(r"^#EXTINF:([0-9.]+)")
_NUMERO = re.compile(r"_(\d+)\.(?:ts|wav)$")


class VideoRefusee(Exception):
    """Nouvelle vidéo refusée : l'espace des originaux est plein de morceaux protégés (D4)."""


@dataclass(frozen=True)
class ConfigDecoupeur:
    node: str
    flux: str
    titre: str
    source: str  # rtsp://…, chemin d'un fichier, « mire » ou « mire:<durée en s> »
    racine: Path  # EDGE_BUFFER_DIR
    temps_reel: bool = True  # fichier ou mire lus à vitesse réelle (-re) ; sans effet en RTSP
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    scrutation_s: float = 0.5
    attente_max_s: float = 30.0
    # EDGE_TRAITEMENT (contrat, section 7, 2026-12-22) : « edge » (Edge-first) ou « cloud »
    # (baseline Cloud-only : seul l'original est gardé, puis envoyé ; le Cloud fait le reste).
    traitement: str = "edge"
    # Fichier importé (edge/importeur.py) : nom de vidéo imposé, mode « import », pas de
    # morceaux d'original (l'original est le fichier déposé, gardé tel quel par l'ingestion) ;
    # une reprise repart du fichier là où la précédente s'est arrêtée (fin_s).
    mode: Literal["direct", "import"] = "direct"
    video: str | None = None
    original: bool = True
    # Source finie (PUT …/fin, contrat section 7 : « fin n'est envoyée que si le flux s'arrête
    # pour de bon ») : quand ffmpeg finit sans erreur, la vidéo est terminée et n'est plus
    # relancée. None : déduit de la source (un fichier ou « mire:<durée> » finissent ; RTSP et
    # « mire » non). Une caméra RTSP sans boucle (CAMERA_BOUCLE=0) se déclare par
    # EDGE_SOURCE_FINIE : ffmpeg sort aussi avec le code 0 si la caméra plante et redémarre.
    source_finie: bool | None = None

    @property
    def finie(self) -> bool:
        if self.source_finie is not None:
            return self.source_finie
        return not (self.source.startswith("rtsp://") or self.source == "mire")

    def __post_init__(self) -> None:
        for nom in ("node", "flux"):
            if not re.match(IDENT, getattr(self, nom)):
                raise ValueError(f"{nom} invalide : seulement a-z, 0-9 et « - »")
        if self.traitement not in ("edge", "cloud"):
            raise ValueError(f"traitement invalide : {self.traitement!r} (edge ou cloud)")
        if self.video is not None and not re.match(IDENT, self.video):
            raise ValueError("video invalide : seulement a-z, 0-9 et « - »")


# --- ffmpeg ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entree:
    arguments: list[str]
    video: str  # flux vidéo pour -filter_complex, ex. « 0:v »
    audio: str | None  # flux audio pour -map, ou None si la source n'a pas de son


def _est_mire(source: str) -> bool:
    return source == "mire" or source.startswith("mire:")


def _options_rtsp() -> list[str]:
    """RTSP par TCP (S1-a) ; -timeout en microsecondes, pour chaque lecture sur la connexion."""
    return ["-rtsp_transport", "tcp", "-timeout", str(SILENCE_SOURCE_S * 1_000_000)]


def source_a_du_son(cfg: ConfigDecoupeur, timeout_s: float = 15) -> bool:
    """Interroge la source avec ffprobe ; lève une exception si elle est injoignable."""
    if _est_mire(cfg.source):
        return True
    transport = _options_rtsp() if cfg.source.startswith("rtsp://") else []
    sortie = subprocess.run(  # noqa: S603 (liste d'arguments, sans shell)
        [cfg.ffprobe, "-v", "error", *transport, "-select_streams", "a",
         "-show_entries", "stream=index", "-of", "csv=p=0", cfg.source],
        capture_output=True, text=True, timeout=timeout_s, check=True,
    )
    return bool(sortie.stdout.strip())


def entree_ffmpeg(cfg: ConfigDecoupeur, audio: bool, debut_s: float = 0.0) -> Entree:
    """`debut_s` : position de départ dans un fichier (reprise d'un import), sans effet sinon."""
    vitesse = ["-re"] if cfg.temps_reel else []
    if _est_mire(cfg.source):
        duree = cfg.source.partition(":")[2]
        fin = f":duration={duree}" if duree else ""
        return Entree(
            [*vitesse, "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30{fin}",
             *vitesse, "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000{fin}"],
            "0:v", "1:a",
        )
    if cfg.source.startswith("rtsp://"):
        return Entree([*_options_rtsp(), "-i", cfg.source], "0:v", "0:a" if audio else None)
    position = ["-ss", f"{debut_s:.3f}"] if debut_s > 0 else []
    return Entree([*vitesse, *position, "-i", cfg.source], "0:v", "0:a" if audio else None)


def commande_cloud(cfg: ConfigDecoupeur, entree: Entree, dossier: Path, reprise: int,
                   original: int) -> list[str]:
    """Traitement « cloud » (baseline Cloud-only) : une seule sortie, l'original, en morceaux
    d'environ 6 s. Une caméra est recopiée sans réencodage (`-c copy`). La mire n'a pas de flux
    encodé à recopier : elle est encodée une fois, comme le ferait une caméra (H.264, image clé
    toutes les 2 s, AAC)."""
    cmd = [cfg.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           *entree.arguments, "-map", entree.video]
    if entree.audio:
        cmd += ["-map", entree.audio]
    if _est_mire(cfg.source):
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-force_key_frames", f"expr:gte(t,n_forced*{IMAGE_CLE_S})",
                "-sc_threshold", "0", "-c:a", "aac", "-b:a", "96k"]
    else:
        cmd += ["-c", "copy"]
    return [
        *cmd, "-f", "segment", "-segment_time", str(SEGMENT_S),
        "-segment_start_number", str(original), "-segment_format", "mpegts",
        "-segment_list", str(dossier / "original" / f"morceaux-r{reprise}.csv"),
        "-segment_list_type", "csv",
        str(dossier / "original" / "orig_%06d.ts"),
    ]


def commande_ffmpeg(
    cfg: ConfigDecoupeur, entree: Entree, dossier: Path, reprise: int, segment: int, bloc: int,
    original: int = 0,
) -> list[str]:
    """Un seul ffmpeg, un seul décodage, trois sorties (quatre avec l'original)."""
    filtre = (f"[{entree.video}]split=2[a][b];"
              "[a]scale=-2:360[v360p];[b]scale=-2:480[v480p]")
    cmd = [cfg.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           *entree.arguments, "-filter_complex", filtre]
    for variante, plafond in PLAFONDS_KBITS.items():
        cmd += ["-map", f"[v{variante}]"]
        if entree.audio:
            cmd += ["-map", entree.audio, "-c:a", "aac", "-b:a", "96k", "-ac", "2"]
        cmd += [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-maxrate", f"{plafond}k", "-bufsize", f"{2 * plafond}k",
            "-force_key_frames", f"expr:gte(t,n_forced*{IMAGE_CLE_S})", "-sc_threshold", "0",
            "-f", "hls", "-hls_time", str(SEGMENT_S), "-hls_list_size", "0",
            "-hls_flags", "temp_file", "-start_number", str(segment),
            "-hls_segment_filename", str(dossier / variante / "seg_%06d.ts"),
            str(dossier / variante / f"index-r{reprise}.m3u8"),
        ]
    if entree.audio:
        cmd += [
            # Paquets de 100 ms (1 600 échantillons) : les blocs se coupent à 30,000 s pile.
            "-map", entree.audio, "-vn", "-af",
            "aresample=16000,aformat=sample_fmts=s16:channel_layouts=mono,asetnsamples=n=1600:p=0",
            "-c:a", "pcm_s16le",
            "-f", "segment", "-segment_time", str(BLOC_AUDIO_S),
            "-segment_start_number", str(bloc), "-segment_format", "wav",
            "-segment_list", str(dossier / "audio" / f"blocs-r{reprise}.csv"),
            "-segment_list_type", "csv",
            str(dossier / "audio" / "blk_%06d.wav"),
        ]
    if cfg.original and not _est_mire(cfg.source):
        # 4e sortie (D1, D4 ; décision du 2026-12-16) : l'original recopié sans réencodage, en
        # morceaux d'environ 6 s coupés sur les images clés de la source. Même horloge que les
        # autres sorties : la liste CSV donne les bornes de chaque morceau depuis le début de la
        # reprise. Numéros continus d'une reprise à l'autre (prochain_original, #89) : rien n'est
        # écrasé après une relance de ffmpeg.
        # La mire n'a pas d'original (images générées, aucun flux encodé à recopier).
        cmd += ["-map", entree.video]
        if entree.audio:
            cmd += ["-map", entree.audio]
        cmd += [
            "-c", "copy",
            "-f", "segment", "-segment_time", str(SEGMENT_S),
            "-segment_start_number", str(original), "-segment_format", "mpegts",
            "-segment_list", str(dossier / "original" / f"morceaux-r{reprise}.csv"),
            "-segment_list_type", "csv",
            str(dossier / "original" / "orig_%06d.ts"),
        ]
    return cmd


def lire_liste_hls(chemin: Path) -> list[tuple[str, float]]:
    """Segments terminés d'une liste HLS : (nom du fichier, durée), dans l'ordre."""
    if not chemin.exists():
        return []
    segments, duree = [], None
    for ligne in chemin.read_text().splitlines():
        if m := _EXTINF.match(ligne):
            duree = float(m.group(1))
        elif ligne and not ligne.startswith("#") and duree is not None:
            segments.append((Path(ligne.strip()).name, duree))
            duree = None
    return segments


def lire_liste_blocs(chemin: Path) -> list[tuple[str, float, float]]:
    """Blocs audio terminés : (nom du fichier, début, fin), en secondes depuis la reprise."""
    if not chemin.exists():
        return []
    blocs = []
    for ligne in chemin.read_text().splitlines():
        champs = ligne.strip().split(",")
        if len(champs) == 3:
            blocs.append((Path(champs[0]).name, float(champs[1]), float(champs[2])))
    return blocs


# --- superviseur ----------------------------------------------------------------------------


class Decoupeur:
    """Tient l'état d'une vidéo, lance ffmpeg et publie les éléments terminés."""

    def __init__(self, cfg: ConfigDecoupeur) -> None:
        self.cfg = cfg
        self.video: VideoMeta | None = None
        self.etat = EtatDecoupeur()
        self._original_en_panne: set[int] = set()  # reprises déjà signalées
        for nom in (*FILES, "flux", "videos"):
            (cfg.racine / nom).mkdir(parents=True, exist_ok=True)

    @property
    def dossier(self) -> Path:
        assert self.video is not None  # noqa: S101
        return self.cfg.racine / "videos" / self.video.video

    # Vidéo et état

    def reprendre(self) -> bool:
        """Reprend la vidéo en cours du flux (pointeur flux/<flux>.json) ; vrai s'il y en a une."""
        pointeur = self.cfg.racine / "flux" / f"{self.cfg.flux}.json"
        if pointeur.exists():
            dossier = self.cfg.racine / "videos" / json.loads(pointeur.read_text())["video"]
            if (dossier / "etat.json").exists():
                self.video = VideoMeta.model_validate_json((dossier / "video.json").read_text())
                self.etat = EtatDecoupeur.model_validate_json((dossier / "etat.json").read_text())
                log.info("reprise de la vidéo en cours", extra={"video": self.video.video})
                return True
        return False

    def ouvrir_video(self, audio: bool) -> None:
        """Reprend la vidéo en cours du flux s'il y en a une, sinon en commence une."""
        pointeur = self.cfg.racine / "flux" / f"{self.cfg.flux}.json"
        if self.reprendre():
            return
        if nouvelles_videos_refusees(self.cfg.racine):  # D4, S2-3 : refus visible
            log.error("nouvelle vidéo refusée : espace des originaux plein de morceaux protégés",
                      extra={"flux": self.cfg.flux})
            raise VideoRefusee(self.cfg.flux)
        debut = datetime.now(UTC)
        self.video = VideoMeta(
            node=self.cfg.node, video=self.cfg.video or f"{self.cfg.flux}-{debut:%Y%m%d-%H%M%S}",
            titre=self.cfg.titre, mode=self.cfg.mode, debut=format_utc(debut), audio=audio,
            traitement=self.cfg.traitement,
        )
        self.etat = EtatDecoupeur()
        for variante in (*PLAFONDS_KBITS, "audio", "st"):
            (self.dossier / variante).mkdir(parents=True, exist_ok=True)
        ecrire_json(self.dossier / "video.json", self.video)
        self._enregistrer_etat()
        self._publier_video()
        ecrire_json(pointeur, {"video": self.video.video})
        log.info("nouvelle vidéo", extra={"video": self.video.video, "audio": audio})

    @property
    def terminee(self) -> bool:
        return self.video is not None and (self.dossier / FIN).exists()

    def terminer(self) -> dict | None:
        """Vidéo terminée : fin.json écrit une fois, et son descripteur déposé dans a-envoyer/.

        Renvoie le corps du `PUT …/fin`, ou None si la vidéo n'a aucun segment. `dernier_segment`
        (décision de Luciano du 2026-12-23) : numéro du dernier segment en traitement `edge` ;
        numéro du dernier morceau de l'original en traitement `cloud`. Rappelé après un arrêt
        brutal, il redépose le descripteur s'il manque, avec le même corps (idempotence).
        """
        assert self.video is not None  # noqa: S101
        fichier = self.dossier / FIN
        if fichier.exists():
            corps = json.loads(fichier.read_text())
        else:
            dernier = (self.etat.prochain_original if self.video.traitement == "cloud"
                       else self.etat.prochain_segment) - 1
            if dernier < 0:
                log.warning("vidéo terminée sans segment : pas de fin à envoyer",
                            extra={"video": self.video.video})
                return None
            corps = {"dernier_segment": dernier, "fin": utc_now()}
            ecrire_json(fichier, corps)
            log.info("vidéo terminée", extra={"video": self.video.video, **corps})
        d = Descripteur(
            type="fin", variante="fin", node=self.cfg.node, video=self.video.video,
            cle=EventId(self.cfg.node, self.video.video, variante="fin").key(),
            fichier=fichier.relative_to(self.cfg.racine).as_posix(),
            octets=fichier.stat().st_size, sha256=sha256(fichier), produit=corps["fin"],
        )
        if not self._deja_publie(d.nom_fichier()):
            self._deposer(d, "a-envoyer")
        return corps

    def _enregistrer_etat(self) -> None:
        ecrire_json(self.dossier / "etat.json", self.etat)

    # Descripteurs

    def _deja_publie(self, nom: str) -> bool:
        return any((self.cfg.racine / file / nom).exists() for file in FILES)

    def _deposer(self, d: Descripteur, file: str) -> None:
        ecrire_json(self.cfg.racine / file / d.nom_fichier(), d)
        log.info("élément prêt", extra={**d.event_id().log_fields(), "file": file})

    def _publier_video(self) -> None:
        assert self.video is not None  # noqa: S101
        fichier = self.dossier / "video.json"
        self._deposer(Descripteur(
            type="video", cle=EventId(self.cfg.node, self.video.video).key(),
            node=self.cfg.node, video=self.video.video,
            fichier=fichier.relative_to(self.cfg.racine).as_posix(),
            octets=fichier.stat().st_size, sha256=sha256(fichier), produit=utc_now(),
        ), "a-envoyer")

    def _publier_element(
        self, type_: str, variante: str, fichier: Path, reprise: Reprise, debut_s: float,
        duree_s: float, file: str,
    ) -> tuple[int, bool]:
        """Dépose le descripteur s'il n'existe pas encore.

        Renvoie le numéro de l'élément et s'il vient d'être publié. Le numéro sert aux compteurs
        même pour un élément déjà publié : un arrêt brutal entre le dépôt du descripteur et
        l'écriture de etat.json ne doit pas faire réutiliser un numéro.
        """
        assert self.video is not None  # noqa: S101
        numero = int(_NUMERO.search(fichier.name).group(1))
        cle = EventId(self.cfg.node, self.video.video, numero, variante).key()
        if self._deja_publie(cle.replace("/", "__") + ".json"):
            return numero, False
        if not fichier.exists():  # déjà traité et supprimé par le buffer (D4), descripteur compris
            return numero, False
        produit = utc_now()
        self._deposer(Descripteur(
            type=type_, cle=cle, node=self.cfg.node, video=self.video.video, numero=numero,
            variante=variante, reprise=reprise.reprise,
            fichier=fichier.relative_to(self.cfg.racine).as_posix(),
            octets=fichier.stat().st_size, sha256=sha256(fichier),
            debut_s=round(debut_s, 3), duree_s=round(duree_s, 3), produit=produit,
        ), file)
        metriques.elements_publies.labels(type_, variante, self.video.mode).inc()
        if type_ == "segment" and self.video.mode == "direct":
            # Fin des images du segment, à l'horloge de la vidéo (debut + decalage des reprises).
            fin = metriques.instant(self.video.debut) + debut_s + duree_s
            metriques.retard_publication.labels(variante).observe(
                max(0.0, metriques.instant(produit) - fin))
        return numero, True

    def scruter(self, reprise: Reprise) -> int:
        """Publie les segments, blocs et morceaux d'original terminés ; renvoie le nombre publié."""
        publies = 0
        r = reprise.reprise
        avant = self.etat.model_copy(deep=True)
        for variante in PLAFONDS_KBITS:
            position = reprise.decalage_s
            for nom, duree in lire_liste_hls(self.dossier / variante / f"index-r{r}.m3u8"):
                numero, publie = self._publier_element(
                    "segment", variante, self.dossier / variante / nom, reprise, position, duree,
                    "a-envoyer")
                position += duree
                publies += publie
                self.etat.prochain_segment = max(self.etat.prochain_segment, numero + 1)
                self.etat.fin_s = max(self.etat.fin_s, round(position, 3))
        for nom, debut, fin in lire_liste_blocs(self.dossier / "audio" / f"blocs-r{r}.csv"):
            numero, publie = self._publier_element(
                "audio", "audio", self.dossier / "audio" / nom, reprise,
                reprise.decalage_s + debut, fin - debut, "a-transcrire")
            publies += publie
            self.etat.prochain_bloc = max(self.etat.prochain_bloc, numero + 1)
        original = self.dossier / "original"
        # Traitement « cloud » : les morceaux de l'original sont ce que l'Edge envoie (contrat,
        # section 5) ; ils vont dans a-envoyer/ et donnent la fin de la vidéo.
        cloud = self.video.traitement == "cloud"
        for nom, debut, fin in lire_liste_blocs(original / f"morceaux-r{r}.csv"):
            numero, publie = self._publier_element(
                "original", "original", original / nom, reprise, reprise.decalage_s + debut,
                fin - debut, "a-envoyer" if cloud else "originaux")
            publies += publie
            self.etat.prochain_original = max(self.etat.prochain_original, numero + 1)
            if cloud:
                self.etat.fin_s = max(self.etat.fin_s, round(reprise.decalage_s + fin, 3))
        if self.etat != avant:
            self._enregistrer_etat()
        self._surveiller_original(r)
        return publies

    def _surveiller_original(self, r: int) -> None:
        """Signale une fois par reprise un original qui ne suit plus les segments.

        Selon la version de ffmpeg, une panne de la sortie de l'original (disque plein, dossier
        disparu) arrête tout ffmpeg (8.x : relance, nouvelle reprise) ou seulement cette sortie
        (6.1 : le direct continue, sans original et sans erreur avant l'arrêt de ffmpeg).
        Ce contrôle rend le second cas visible dans les journaux.
        """
        if (not self.cfg.original or _est_mire(self.cfg.source) or r in self._original_en_panne
                or self.video.traitement == "cloud"):
            return
        segments = len(lire_liste_hls(self.dossier / "480p" / f"index-r{r}.m3u8"))
        morceaux = len(lire_liste_blocs(self.dossier / "original" / f"morceaux-r{r}.csv"))
        # Morceaux coupés sur les images clés de la source : jusqu'à un morceau de retard normal.
        if segments - morceaux >= RETARD_ORIGINAL_MAX:
            self._original_en_panne.add(r)
            log.warning("original en retard ou en panne", extra={
                "video": self.video.video, "reprise": r, "segments": segments,
                "morceaux_original": morceaux})

    # Reprises

    def _nouvelle_reprise(self) -> Reprise:
        assert self.video is not None  # noqa: S101
        lancee = utc_now()
        ecoule = datetime.fromisoformat(lancee) - datetime.fromisoformat(self.video.debut)
        if not self.etat.reprises:
            decalage = 0.0
        elif self.cfg.mode == "import":  # le fichier repart là où il s'est arrêté
            decalage = self.etat.fin_s
        else:  # le direct a continué pendant l'arrêt
            decalage = max(ecoule.total_seconds(), self.etat.fin_s)
        reprise = Reprise(
            reprise=len(self.etat.reprises), lancee=lancee,
            premier_segment=self.etat.prochain_segment, premier_bloc=self.etat.prochain_bloc,
            premier_original=self.etat.prochain_original, decalage_s=round(decalage, 3),
        )
        self.etat.reprises.append(reprise)
        self._enregistrer_etat()
        return reprise

    def executer_reprise(self, arret: threading.Event | None = None,
                         interrompre: Callable[[], bool] | None = None) -> int | None:
        """Lance ffmpeg une fois et publie ce qu'il produit jusqu'à son arrêt.

        `interrompre`, consulté à chaque scrutation, arrête ffmpeg proprement comme `arret`
        (imports ralentis quand le buffer se remplit, edge/importeur.py).
        Renvoie le code de sortie de ffmpeg, ou None si la source est injoignable.
        """
        arret = arret or threading.Event()
        try:
            audio = source_a_du_son(self.cfg)
        except (subprocess.SubprocessError, OSError) as erreur:
            log.warning("source injoignable", extra={"source": self.cfg.source,
                                                      "erreur": str(erreur)[:300]})
            return None
        if self.video is None:
            try:
                self.ouvrir_video(audio)
            except VideoRefusee:
                return None  # nouvel essai après l'attente croissante de `executer`
        for ancienne in self.etat.reprises:  # éléments terminés juste avant un arrêt brutal
            self.scruter(ancienne)
        reprise = self._nouvelle_reprise()
        metriques.reprises_ffmpeg.labels(self.video.mode).inc()
        # Dossier de l'original, créé à chaque reprise : une vidéo commencée avant la 4e sortie
        # (état repris après une mise à jour) ne l'a pas encore.
        (self.dossier / "original").mkdir(exist_ok=True)
        entree = entree_ffmpeg(self.cfg, audio and self.video.audio,
                               reprise.decalage_s if self.cfg.mode == "import" else 0.0)
        if self.video.traitement == "cloud":  # traitement fixé à la création de la vidéo
            cmd = commande_cloud(self.cfg, entree, self.dossier, reprise.reprise,
                                 reprise.premier_original)
        else:
            cmd = commande_ffmpeg(self.cfg, entree, self.dossier, reprise.reprise,
                                  reprise.premier_segment, reprise.premier_bloc,
                                  reprise.premier_original)
        log.info("lancement de ffmpeg", extra={
            "video": self.video.video, "reprise": reprise.reprise,
            "traitement": self.video.traitement,
            "premier_segment": reprise.premier_segment, "premier_bloc": reprise.premier_bloc,
            "premier_original": reprise.premier_original,
        })
        with open(self.dossier / f"ffmpeg-r{reprise.reprise}.log", "wb") as erreurs:
            ffmpeg = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=erreurs)  # noqa: S603
            while ffmpeg.poll() is None:
                self.scruter(reprise)
                if arret.wait(self.cfg.scrutation_s) or (interrompre and interrompre()):
                    ffmpeg.send_signal(signal.SIGINT)  # ffmpeg ferme proprement ses fichiers
                    try:
                        ffmpeg.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        ffmpeg.kill()
            code = ffmpeg.wait()
        self.scruter(reprise)
        niveau = logging.INFO if code == 0 or arret.is_set() else logging.WARNING
        log.log(niveau, "arrêt de ffmpeg", extra={"code": code, "reprise": reprise.reprise})
        return code

    def executer(self, arret: threading.Event) -> None:
        """Boucle du découpeur : relance ffmpeg après chaque arrêt, attente croissante.

        Source finie et ffmpeg sorti sans erreur : la vidéo est terminée (fin.json), ffmpeg
        n'est plus relancé. Un redémarrage du conteneur ne la rouvre pas : rien ne se passe
        jusqu'à l'arrêt (pour une nouvelle vidéo, changer EDGE_FLUX ou effacer flux/<flux>.json).
        """
        attente = 1.0
        while not arret.is_set():
            if self.video is None:
                self.reprendre()
            if self.terminee:
                log.info("vidéo du flux terminée : découpeur au repos",
                         extra={"video": self.video.video})
                arret.wait()
                break
            debut = time.monotonic()
            code = self.executer_reprise(arret)
            if arret.is_set():
                break
            if code == 0 and self.cfg.finie:
                self.terminer()
                continue
            # Une reprise qui a tenu plus d'une minute remet l'attente à 1 s.
            if time.monotonic() - debut > 60:
                attente = 1.0
            else:
                attente = min(attente * 2, self.cfg.attente_max_s)
            log.info("relance de ffmpeg prévue", extra={"attente_s": attente})
            arret.wait(attente)

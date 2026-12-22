"""Ingestion des fichiers importés (S1-1, D7, S1-a) : ffprobe, normalisation, quarantaine.

Un fichier vidéo de n'importe quel format, déposé dans `entree/`, est inspecté par ffprobe puis
ramené au format interne (le même que celui de la caméra simulée, camera/preparer_source.sh) :
H.264 sans images B, petit côté ≤ 720, rotation appliquée, pixels carrés, 30 images/s au plus
à cadence fixe, image clé toutes les 2 s, son AAC 48 kHz stéréo pris sur la piste par défaut.
Sans exigence de temps réel (S1-a) : un fichier HEVC 1080p prend le temps qu'il faut.

Dossiers, sous EDGE_IMPORTS_DIR :
- entree/ : dépôt. Un fichier dont le nom commence par « . » ou finit par .tmp ou .part est
  ignoré ; un fichier n'est pris que quand sa taille ne bouge plus (copie terminée) ;
- en-cours/<id>/ : fichier en traitement (repris au redémarrage) ;
- acceptes/<id>/ : source.<ext> (le fichier tel que déposé, jamais modifié), normalise.mp4 et
  ingestion.json (ce que ffprobe a vu, ce qui a été fait) ;
- quarantaine/<id>/ : source.<ext> et raison.json (fichier illisible, sans image, doublon,
  délai dépassé) ;
- bilan.json : nombre de fichiers acceptés et mis en quarantaine, par raison.

Rien n'est supprimé : un fichier refusé est déplacé, avec sa raison, pour qu'on puisse le
regarder. <id> = nom du fichier ramené à [a-z0-9-] + 12 premiers caractères du SHA-256.

Suite : edge/importeur.py passe chaque fichier accepté au découpeur (vidéo `imp-<id>`, mode
« import »). Hors périmètre : afficher la progression (D1 ter).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from common.fichiers import ecrire_json, sha256
from common.timeutil import utc_now
from edge import metriques

log = logging.getLogger("edge.ingestion")

PETIT_COTE_MAX = 720  # comme le direct (S1-a : H.264 ≤ 720p)
IMAGES_S_MAX = 30  # D7 : images/s variables gérées, plafond 30
IMAGE_CLE_S = 2
CRF = 18  # le découpeur réencode encore : on limite la perte de cette étape intermédiaire
IGNORES = (".tmp", ".part")
# Raisons de mise en quarantaine (clés de bilan.json).
ILLISIBLE = "illisible"
SANS_IMAGE = "sans-image"
DOUBLON = "doublon"
DELAI = "delai-depasse"
ECHEC_NORMALISATION = "echec-normalisation"


@dataclass(frozen=True)
class ConfigIngestion:
    racine: Path  # EDGE_IMPORTS_DIR
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    scrutation_s: float = 2.0
    stabilite_s: float = 2.0  # taille inchangée pendant ce temps : copie terminée
    # Délai de normalisation : `facteur_delai` fois la durée de la vidéo, au moins `delai_min_s`.
    # Garde-fou contre un ffmpeg bloqué, pas une exigence de vitesse.
    facteur_delai: float = 20.0
    delai_min_s: float = 300.0
    fils: int = 0  # fils de x264 (0 : choix de x264) ; un nombre fixe rend la sortie reproductible


class Refus(Exception):
    """Le fichier va en quarantaine pour la raison `raison`."""

    def __init__(self, raison: str, detail: str) -> None:
        super().__init__(f"{raison} : {detail}")
        self.raison = raison
        self.detail = detail


def identifiant(nom: str, empreinte: str) -> str:
    """Nom du fichier ramené à [a-z0-9-] (accents retirés), suivi de 12 caractères du SHA-256."""
    base = unicodedata.normalize("NFKD", Path(nom).stem).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:40].strip("-")
    return f"{base or 'import'}-{empreinte[:12]}"


# --- ffprobe --------------------------------------------------------------------------------


def sonder(ffprobe: str, fichier: Path, timeout_s: float = 60) -> dict:
    """Flux et format du fichier ; Refus(ILLISIBLE) si ffprobe n'y comprend rien."""
    try:
        sortie = subprocess.run(  # noqa: S603 (liste d'arguments, sans shell)
            [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
             str(fichier)],
            capture_output=True, text=True, timeout=timeout_s, check=False,
        )
    except subprocess.TimeoutExpired as erreur:
        raise Refus(ILLISIBLE, "ffprobe ne répond pas") from erreur
    if sortie.returncode != 0:
        raise Refus(ILLISIBLE, sortie.stderr.strip()[-500:] or f"code {sortie.returncode}")
    try:
        sonde = json.loads(sortie.stdout or "{}")
    except json.JSONDecodeError as erreur:
        raise Refus(ILLISIBLE, "réponse de ffprobe illisible") from erreur
    if not sonde.get("streams"):
        raise Refus(ILLISIBLE, "aucun flux reconnu")
    return sonde


def _flottant(valeur: object) -> float | None:
    try:
        return float(valeur)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _images_s(texte: str | None) -> float | None:
    if not texte or "/" not in texte:
        return None
    num, _, den = texte.partition("/")
    return float(num) / float(den) if float(den) else None


def _rotation(flux: dict) -> int:
    """Rotation demandée à l'affichage (matrice de rotation des téléphones), en degrés."""
    for donnee in flux.get("side_data_list", []):
        if "rotation" in donnee:
            return int(_flottant(donnee["rotation"]) or 0)
    return int(_flottant(flux.get("tags", {}).get("rotate")) or 0)


@dataclass(frozen=True)
class Choix:
    """Ce que la normalisation prend dans la source."""

    video: dict
    audio: dict | None
    duree_s: float | None


def choisir_flux(sonde: dict) -> Choix:
    """Première vidéo qui n'est pas une pochette ; piste son par défaut, sinon la première."""
    flux = sonde["streams"]
    videos = [f for f in flux if f.get("codec_type") == "video"
              and not f.get("disposition", {}).get("attached_pic")]
    if not videos:
        raise Refus(SANS_IMAGE, "aucun flux vidéo (son seul, pochette ou sous-titres)")
    sons = [f for f in flux if f.get("codec_type") == "audio"]
    par_defaut = [f for f in sons if f.get("disposition", {}).get("default")]
    audio = (par_defaut or sons or [None])[0]
    duree = _flottant(sonde.get("format", {}).get("duration")) \
        or _flottant(videos[0].get("duration"))
    return Choix(videos[0], audio, duree if duree and duree > 0 else None)


# --- ffmpeg ---------------------------------------------------------------------------------


def commande_normalisation(cfg: ConfigIngestion, source: Path, choix: Choix,
                           sortie: Path) -> list[str]:
    """Une commande ffmpeg, un seul fichier de sortie MP4 au format interne."""
    filtres = []
    if choix.video.get("field_order") in ("tt", "bb", "tb", "bt"):
        filtres.append("yadif")  # vidéo entrelacée (caméscope, TNT)
    # La rotation est appliquée par ffmpeg avant ces filtres (autorotate, actif par défaut).
    filtres += [
        # Pixels carrés : un format anamorphosé garde ses proportions d'affichage.
        "scale=trunc(iw*sar/2)*2:trunc(ih/2)*2",
        "setsar=1",
        # Petit côté ≤ 720, sans agrandir ; l'autre côté suit, en nombre pair.
        f"scale=w='if(gte(iw,ih),-2,min({PETIT_COTE_MAX},iw))'"
        f":h='if(gte(iw,ih),min({PETIT_COTE_MAX},ih),-2)'",
        "format=yuv420p",  # 10 bits des téléphones ramenés à 8 bits
    ]
    cmd = [cfg.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(source), "-map", f"0:{choix.video['index']}"]
    if choix.audio is not None:
        cmd += ["-map", f"0:{choix.audio['index']}"]
    cmd += [
        "-vf", ",".join(filtres),
        "-fpsmax", str(IMAGES_S_MAX), "-fps_mode", "cfr",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(CRF), "-profile:v", "high",
        "-bf", "0", "-force_key_frames", f"expr:gte(t,n_forced*{IMAGE_CLE_S})",
        "-sc_threshold", "0",
    ]
    if cfg.fils:
        cmd += ["-threads", str(cfg.fils)]
    if choix.audio is not None:
        cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2"]
    cmd += ["-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
            "-movflags", "+faststart", "-f", "mp4", str(sortie)]
    return cmd


def resume(sonde: dict, choix: Choix | None = None) -> dict:
    """L'essentiel de ce que ffprobe a vu, pour ingestion.json."""
    fmt = sonde.get("format", {})
    video = choix.video if choix else next(
        (f for f in sonde.get("streams", []) if f.get("codec_type") == "video"), None)
    audio = choix.audio if choix else next(
        (f for f in sonde.get("streams", []) if f.get("codec_type") == "audio"), None)
    return {
        "conteneur": fmt.get("format_name"),
        "duree_s": _flottant(fmt.get("duration")),
        "flux": [f"{f.get('index')}:{f.get('codec_type')}:{f.get('codec_name')}"
                 for f in sonde.get("streams", [])],
        "video": None if video is None else {
            "codec": video.get("codec_name"), "largeur": video.get("width"),
            "hauteur": video.get("height"), "rotation": _rotation(video),
            "images_s": _images_s(video.get("avg_frame_rate")),
            "pixels": video.get("pix_fmt"), "balayage": video.get("field_order"),
        },
        "audio": None if audio is None else {
            "codec": audio.get("codec_name"), "frequence": _flottant(audio.get("sample_rate")),
            "canaux": audio.get("channels"), "piste": audio.get("index"),
        },
    }


# --- ingestion ------------------------------------------------------------------------------


class Ingestion:
    """Surveille entree/ et traite les fichiers un par un."""

    def __init__(self, cfg: ConfigIngestion) -> None:
        self.cfg = cfg
        for nom in ("entree", "en-cours", "acceptes", "quarantaine"):
            (cfg.racine / nom).mkdir(parents=True, exist_ok=True)
        self._tailles: dict[Path, tuple[int, float]] = {}  # taille vue et depuis quand
        self._reprendre_en_cours()

    def _reprendre_en_cours(self) -> None:
        """Arrêt pendant un traitement : la source retourne dans entree/, le reste est refait."""
        for dossier in sorted((self.cfg.racine / "en-cours").iterdir()):
            for source in dossier.glob("source.*"):
                nom = json.loads((dossier / "depot.json").read_text())["nom"] \
                    if (dossier / "depot.json").exists() else source.name
                destination = self._libre(self.cfg.racine / "entree" / nom)
                source.rename(destination)
                log.info("import repris après un arrêt", extra={"import": dossier.name})
            shutil.rmtree(dossier)  # ne contient plus que nos fichiers de travail

    @staticmethod
    def _libre(chemin: Path) -> Path:
        """`chemin`, ou `chemin` suffixé de -1, -2… s'il existe déjà."""
        n, candidat = 0, chemin
        while candidat.exists():
            n += 1
            candidat = chemin.with_name(f"{chemin.stem}-{n}{chemin.suffix}")
        return candidat

    # Dépôt

    def fichiers_prets(self) -> list[Path]:
        """Fichiers déposés dont la taille n'a pas bougé depuis `stabilite_s`."""
        maintenant = time.monotonic()
        prets, vus = [], {}
        for chemin in sorted((self.cfg.racine / "entree").iterdir()):
            if (not chemin.is_file() or chemin.name.startswith(".")
                    or chemin.name.endswith(IGNORES)):
                continue
            taille = chemin.stat().st_size
            ancienne, depuis = self._tailles.get(chemin, (None, maintenant))
            if ancienne != taille:
                depuis = maintenant
            vus[chemin] = (taille, depuis)
            if maintenant - depuis >= self.cfg.stabilite_s:
                prets.append(chemin)
        self._tailles = vus
        return prets

    # Traitement d'un fichier

    def traiter(self, depose: Path) -> tuple[str, str]:
        """Accepte ou met en quarantaine `depose` ; renvoie (« acceptes » ou la raison, id)."""
        empreinte = sha256(depose)
        ident = identifiant(depose.name, empreinte)
        champs = {"import": ident, "fichier": depose.name}
        travail = self.cfg.racine / "en-cours" / ident
        if travail.exists():  # même contenu déposé deux fois pendant le traitement
            shutil.rmtree(travail)
        travail.mkdir(parents=True)
        source = travail / f"source{depose.suffix.lower()}"
        depose.rename(source)
        depot = {"nom": depose.name, "octets": source.stat().st_size, "sha256": empreinte,
                 "recu": utc_now()}
        ecrire_json(travail / "depot.json", depot)
        log.info("import reçu", extra={**champs, "octets": depot["octets"]})
        debut = time.monotonic()
        try:
            if deja := sorted((self.cfg.racine / "acceptes").glob(f"*-{empreinte[:12]}")):
                raise Refus(DOUBLON, f"même contenu déjà accepté : acceptes/{deja[0].name}")
            sonde = sonder(self.cfg.ffprobe, source)
            choix = choisir_flux(sonde)
            sortie, avertissements = self._normaliser(source, choix, travail)
            verification = sonder(self.cfg.ffprobe, sortie)
            if not any(f.get("codec_type") == "video" for f in verification["streams"]):
                raise Refus(ECHEC_NORMALISATION, "aucune image dans le fichier normalisé")
        except Refus as refus:
            return self._mettre_en_quarantaine(travail, ident, depot, refus, champs), ident
        duree_sortie = _flottant(verification.get("format", {}).get("duration"))
        # Fichier en partie abîmé : ce qui se décode est gardé, et le manque est signalé.
        incomplet = bool(choix.duree_s and duree_sortie is not None
                         and duree_sortie < 0.9 * choix.duree_s)
        ecrire_json(travail / "ingestion.json", {
            "schema": 1, "id": ident, "depot": depot, "source": resume(sonde, choix),
            "sortie": {**resume(verification), "fichier": sortie.name,
                       "octets": sortie.stat().st_size, "sha256": sha256(sortie)},
            "incomplet": incomplet, "avertissements": avertissements,
            "calcul_s": round(time.monotonic() - debut, 3), "produit": utc_now(),
        })
        travail.rename(self.cfg.racine / "acceptes" / ident)
        niveau = logging.WARNING if incomplet or avertissements else logging.INFO
        log.log(niveau, "import accepté", extra={
            **champs, "incomplet": incomplet, "avertissements": len(avertissements),
            "duree_s": duree_sortie})
        self._ecrire_bilan()
        return "acceptes", ident

    def _normaliser(self, source: Path, choix: Choix,
                    travail: Path) -> tuple[Path, list[str]]:
        sortie = travail / "normalise.mp4"
        tmp = travail / "normalise.mp4.tmp"
        delai = max(self.cfg.delai_min_s, self.cfg.facteur_delai * (choix.duree_s or 0))
        cmd = commande_normalisation(self.cfg, source, choix, tmp)
        try:
            resultat = subprocess.run(  # noqa: S603
                cmd, capture_output=True, text=True, timeout=delai, check=False)
        except subprocess.TimeoutExpired as erreur:
            tmp.unlink(missing_ok=True)
            raise Refus(DELAI, f"normalisation arrêtée après {delai:.0f} s") from erreur
        erreurs = [ligne for ligne in resultat.stderr.splitlines() if ligne.strip()]
        if resultat.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            raise Refus(ECHEC_NORMALISATION,
                        "\n".join(erreurs[-10:]) or f"code {resultat.returncode}")
        tmp.rename(sortie)
        return sortie, erreurs[:20]

    def _mettre_en_quarantaine(self, travail: Path, ident: str, depot: dict, refus: Refus,
                               champs: dict) -> str:
        (travail / "normalise.mp4.tmp").unlink(missing_ok=True)
        ecrire_json(travail / "raison.json", {
            "schema": 1, "id": ident, "depot": depot, "raison": refus.raison,
            "detail": refus.detail, "produit": utc_now(),
        })
        destination = self._libre(self.cfg.racine / "quarantaine" / ident)
        travail.rename(destination)
        log.warning("import mis en quarantaine", extra={
            **champs, "raison": refus.raison, "detail": refus.detail[:300],
            "dossier": destination.name})
        self._ecrire_bilan()
        return refus.raison

    # Bilan

    def bilan(self) -> dict:
        """Nombre de fichiers acceptés, et mis en quarantaine par raison (D7 : comptés)."""
        raisons: dict[str, int] = {}
        for dossier in (self.cfg.racine / "quarantaine").iterdir():
            fichier = dossier / "raison.json"
            raison = json.loads(fichier.read_text())["raison"] if fichier.exists() else "inconnue"
            raisons[raison] = raisons.get(raison, 0) + 1
        acceptes = list((self.cfg.racine / "acceptes").iterdir())
        incomplets = sum(
            json.loads((d / "ingestion.json").read_text()).get("incomplet", False)
            for d in acceptes if (d / "ingestion.json").exists())
        return {"acceptes": len(acceptes), "incomplets": incomplets,
                "quarantaine": sum(raisons.values()), "raisons": dict(sorted(raisons.items()))}

    def _ecrire_bilan(self) -> None:
        ecrire_json(self.cfg.racine / "bilan.json", {**self.bilan(), "produit": utc_now()})

    # Boucle

    def scruter(self) -> int:
        """Traite les fichiers prêts ; renvoie leur nombre."""
        prets = self.fichiers_prets()
        for fichier in prets:
            resultat, _ = self.traiter(fichier)
            metriques.imports.labels("accepte" if resultat == "acceptes" else resultat).inc()
        return len(prets)

    def executer(self, arret: threading.Event) -> None:
        """Boucle de l'ingestion : un fichier à la fois, jusqu'à `arret`."""
        while not arret.is_set():
            self.scruter()
            arret.wait(self.cfg.scrutation_s)

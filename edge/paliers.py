"""Paliers de dégradation, rattrapage depuis l'original et conservation des originaux (S2-3, D4).

Principe de D4 : « ne pas produire ce qu'on ne pourra pas envoyer », mais rien n'est jeté.

Jauge : les octets en attente d'envoi dans le buffer, rapportés au plafond `plafond_envoi`.
- Palier 0 (normal) : tout part.
- Palier 1 (jauge ≥ 50 %) : le 480p et l'audio Opus du direct sont différés ; partent la vidéo,
  les sous-titres et le 360p.
- Palier 2 (jauge ≥ 80 %) : le 360p est différé aussi ; ne partent que les métadonnées (vidéo et
  sous-titres).
Le palier monte dès que la jauge passe un seuil ; il ne redescend que sous un seuil plus bas
(hystérésis : 30 % pour quitter le palier 1, 60 % pour quitter le palier 2) et après au moins
`maintien_s` dans le palier, pour ne pas osciller.

Différer un segment : il sort de la file d'envoi. Son fichier est supprimé seulement si des
morceaux gardés de l'original le couvrent entièrement ; sinon (mire sans original, morceau pas
encore publié) le fichier est gardé et le segment repartira tel quel.

Rattrapage, « après la crise » : revenu au palier 0, maintenu au moins `maintien_s`, jauge sous
le seuil de sortie du palier 1. Les segments différés reviennent un par un dans la file, 360p
avant 480p, le plus ancien d'abord : tels quels si leur fichier est là, sinon réencodés depuis
les morceaux de l'original (ffmpeg, mêmes réglages que le découpeur ; un seul réencodage à la
fois, dans un fil à part). Ils partent ensuite comme du rattrapage (partage de S2-2). Le
rattrapage reste en pause si la jauge remonte au-dessus du seuil de sortie du palier 1.

Originaux (D4, « conservation des originaux ») : un morceau est protégé tant qu'une version
(360p ou 480p) qui le chevauche n'est pas définitive (confirmée, refusée ou perdue). Au-delà du
plafond `plafond_originaux`, les morceaux non protégés sont supprimés, les plus anciens d'abord,
jusqu'à 90 % du plafond. S'il ne reste que des morceaux protégés au-dessus du plafond, les
nouvelles vidéos sont refusées, et c'est visible : journal d'erreur, fichier d'état
`etat-buffer.json` lu par le découpeur.

Seuls les fichiers d'importation devraient ralentir leur lecture au lieu de changer de palier
(D4) : il n'y a pas encore d'importation, les paliers s'appliquent aux vidéos « direct ».
"""

from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from common.contrat import Descripteur
from common.fichiers import ecrire_atomique, ecrire_json, sha256
from common.timeutil import utc_now
from edge.buffer import (
    ETAT_BUFFER,
    FICHIER_ABSENT,
    ORIGINAL_ABSENT,
    RATTRAPAGE_ECHOUE,
    Buffer,
    cle_du_nom,
)
from edge.decoupeur import IMAGE_CLE_S, PLAFONDS_KBITS

log = logging.getLogger("edge.paliers")

# L'audio Opus (#116) est différé avec le 480p : le brouillon reste le sous-titre (dégradation
# déclarée) ; son fichier est toujours gardé, il ne se refait pas depuis l'original.
VARIANTES_DIFFEREES = {0: (), 1: ("480p", "opus"), 2: ("360p", "480p", "opus")}
_HAUTEUR = {"360p": 360, "480p": 480}
MO = 1024 * 1024


@dataclass(frozen=True)
class ConfigPaliers:
    plafond_envoi: int = 256 * MO  # EDGE_PLAFOND_ENVOI_MO : jauge des paliers (à mesurer)
    plafond_originaux: int = 4096 * MO  # EDGE_PLAFOND_ORIGINAUX_MO (à mesurer)
    entree_palier1: float = 0.5  # D4 : « palier 1 (~50 %) »
    entree_palier2: float = 0.8  # D4 : « palier 2 (~80 %) »
    sortie_palier1: float = 0.3  # hystérésis (D5)
    sortie_palier2: float = 0.6
    maintien_s: float = 60.0  # temps minimal dans un palier avant de redescendre
    nettoyage_originaux: float = 0.9  # on supprime jusqu'à 90 % du plafond
    essais_rattrapage: int = 5  # réencodages ratés avant de compter le segment perdu
    ffmpeg: str = "ffmpeg"
    periode_s: float = 1.0  # intervalle minimal entre deux évaluations

    def __post_init__(self) -> None:
        if not (0 < self.sortie_palier1 < self.entree_palier1 <= self.sortie_palier2
                < self.entree_palier2):
            raise ValueError("seuils des paliers incohérents")


class Paliers:
    """Machine à paliers avec hystérésis et temps de maintien."""

    def __init__(self, cfg: ConfigPaliers, maintenant: float | None = None) -> None:
        self.cfg = cfg
        self.palier = 0
        self.depuis = time.monotonic() if maintenant is None else maintenant

    def evaluer(self, jauge: float, maintenant: float) -> int:
        """Nouveau palier pour une jauge (octets en attente / plafond)."""
        c = self.cfg
        cible = 2 if jauge >= c.entree_palier2 else 1 if jauge >= c.entree_palier1 else 0
        if cible > self.palier:
            nouveau = cible
        elif maintenant - self.depuis < c.maintien_s:
            nouveau = self.palier
        elif self.palier == 2 and jauge < c.sortie_palier2:
            nouveau = 1 if jauge >= c.sortie_palier1 else 0
        elif self.palier == 1 and jauge < c.sortie_palier1:
            nouveau = 0
        else:
            nouveau = self.palier
        if nouveau != self.palier:
            self.palier, self.depuis = nouveau, maintenant
        return self.palier

    def apres_la_crise(self, jauge: float, maintenant: float) -> bool:
        """Rattrapage permis : palier 0 depuis `maintien_s`, jauge sous la sortie du palier 1."""
        return (self.palier == 0 and maintenant - self.depuis >= self.cfg.maintien_s
                and jauge < self.cfg.sortie_palier1)


# --- Réencodage depuis l'original -------------------------------------------------------------


def commande_rattrapage(ffmpeg: str, morceaux: list[Path], decalage_s: float, debut_s: float,
                        duree_s: float, variante: str, sortie: Path) -> list[str]:
    """ffmpeg : morceaux de l'original → un segment MPEG-TS de la variante, mêmes réglages
    que le découpeur (H.264 veryfast, CRF 23 plafonné, image clé toutes les 2 s, AAC)."""
    plafond = PLAFONDS_KBITS[variante]
    return [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-i", "concat:" + "|".join(str(m) for m in morceaux),
        "-ss", f"{decalage_s:.3f}", "-t", f"{duree_s:.3f}",
        "-map", "0:v:0", "-map", "0:a:0?",
        "-vf", f"scale=-2:{_HAUTEUR[variante]}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-maxrate", f"{plafond}k", "-bufsize", f"{2 * plafond}k",
        "-force_key_frames", f"expr:gte(t,n_forced*{IMAGE_CLE_S})", "-sc_threshold", "0",
        "-c:a", "aac", "-b:a", "96k", "-ac", "2",
        "-output_ts_offset", f"{debut_s:.3f}",  # même horloge que les segments du direct
        "-f", "mpegts", str(sortie),
    ]


@dataclass(frozen=True)
class Refait:
    nom: str
    octets: int
    sha256: str


@dataclass(frozen=True)
class Rate:
    nom: str
    erreur: str


def refaire(racine: Path, ffmpeg: str, d: Descripteur, morceaux: list[tuple[Path, float]]
            ) -> Refait | Rate:
    """Réencode le segment `d` depuis les morceaux (chemin, début) qui le couvrent ; écrit le
    fichier puis le descripteur (« .tmp » puis renommage). Fil à part : aucune écriture en base."""
    nom = d.nom_fichier()
    sortie = racine / d.fichier
    with tempfile.TemporaryDirectory(dir=sortie.parent) as dossier:
        tmp = Path(dossier) / sortie.name
        cmd = commande_rattrapage(ffmpeg, [m for m, _ in morceaux], d.debut_s - morceaux[0][1],
                                  d.debut_s, d.duree_s, d.variante, tmp)
        try:
            fini = subprocess.run(cmd, capture_output=True, timeout=300)  # noqa: S603
        except (OSError, subprocess.TimeoutExpired) as e:
            return Rate(nom, str(e))
        if fini.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
            return Rate(nom, fini.stderr.decode(errors="replace")[-500:] or "sortie vide")
        ecrire_atomique(sortie, tmp.read_bytes())
    nouveau = d.model_copy(update={"octets": sortie.stat().st_size, "sha256": sha256(sortie)})
    ecrire_json(racine / "a-envoyer" / nom, nouveau)
    return Refait(nom, nouveau.octets, nouveau.sha256)


# --- Gestion, appelée par le coordinateur de l'envoyeur ---------------------------------------


class Gestion:
    """Applique paliers, rattrapage et conservation des originaux au buffer.

    Appelée par le fil de l'envoyeur, seul à écrire dans la base ; le réencodage tourne dans un
    fil à part qui n'écrit que des fichiers.
    """

    def __init__(self, buffer: Buffer, cfg: ConfigPaliers) -> None:
        self.buffer = buffer
        self.cfg = cfg
        self.paliers = Paliers(cfg)
        self.refus = False
        self._dernier = float("-inf")
        self._modes: dict[str, str] = {}
        self._atelier = ThreadPoolExecutor(1, "rattrapage")
        self._travail: Future[Refait | Rate] | None = None
        self._nom_travail: str | None = None
        self._etat_ecrit: dict | None = None

    def fermer(self) -> None:
        self._atelier.shutdown(wait=True)

    @property
    def en_cours(self) -> str | None:
        """Segment en cours de réencodage (à ne pas envoyer ni différer)."""
        return self._nom_travail if self._travail is not None else None

    def jauge(self) -> float:
        return self.buffer.backlog()[1] / self.cfg.plafond_envoi

    def tour(self, exclus: set[str], forcer: bool = False) -> int:
        """Une évaluation (au plus une par `periode_s`) ; renvoie le palier."""
        maintenant = time.monotonic()
        if not forcer and maintenant - self._dernier < self.cfg.periode_s:
            return self.paliers.palier
        self._dernier = maintenant
        self.buffer.inscrire_nouveaux()
        self.buffer.inscrire_originaux()
        self._recolter()
        jauge = self.jauge()
        avant = self.paliers.palier
        palier = self.paliers.evaluer(jauge, maintenant)
        if palier != avant:
            log.warning("changement de palier", extra={
                "palier": palier, "avant": avant, "jauge": round(jauge, 3),
                "octets_en_attente": self.buffer.backlog()[1]})
        self._differer(palier, exclus | ({self.en_cours} if self.en_cours else set()))
        if self.paliers.apres_la_crise(self.jauge(), maintenant):
            self._rattraper()
        self._originaux()
        self._ecrire_etat(palier)
        return palier

    # Paliers

    def _mode(self, video: str) -> str:
        if video not in self._modes:
            try:
                meta = json.loads((self.buffer.racine / "videos" / video / "video.json")
                                  .read_text())
                self._modes[video] = meta.get("mode", "direct")
            except (OSError, ValueError):
                return "direct"
        return self._modes[video]

    def _differer(self, palier: int, exclus: set[str]) -> None:
        for r in self.buffer.a_differer(VARIANTES_DIFFEREES[palier], exclus):
            if self._mode(r["video"]) != "direct":
                continue
            if r["type"] == "audio":  # fichier gardé : rien pour le refaire
                if r["etat"] == "en_attente":
                    self.buffer.differer(r["descripteur"], supprimer_fichier=False)
                    log.info("bloc audio différé", extra={
                        "event": cle_du_nom(r["descripteur"]), "palier": palier})
                continue
            couvert = (r["debut_s"] is not None and r["duree_s"] is not None and self.buffer
                       .morceaux(r["video"], r["debut_s"], r["debut_s"] + r["duree_s"]))
            if r["etat"] == "differe" and not couvert:
                continue  # fichier gardé : pas d'original pour le refaire
            self.buffer.differer(r["descripteur"], supprimer_fichier=bool(couvert))
            if r["etat"] == "en_attente":
                log.info("segment différé", extra={
                    "event": cle_du_nom(r["descripteur"]), "palier": palier,
                    "fichier_supprime": bool(couvert)})

    # Rattrapage

    def _rattraper(self) -> None:
        if self._travail is not None:
            return
        for r in self.buffer.differes():
            if self.jauge() >= self.cfg.sortie_palier1:
                return  # la file se remplit : on attendra qu'elle se vide
            nom = r["descripteur"]
            chemin = self.buffer.racine / r["fichier"]
            if chemin.is_file() and sha256(chemin) == r["sha256"]:
                self.buffer.reprendre(nom, r["octets"], r["sha256"])
                log.info("rattrapage : segment remis dans la file",
                         extra={"event": cle_du_nom(nom)})
                continue
            if r["type"] == "audio":
                self.buffer.perdre(nom, FICHIER_ABSENT, "bloc audio différé sans son fichier")
                log.error("rattrapage impossible : fichier audio absent",
                          extra={"event": cle_du_nom(nom)})
                continue
            morceaux = self.buffer.morceaux(r["video"], r["debut_s"],
                                            r["debut_s"] + r["duree_s"])
            if morceaux is None:
                self.buffer.perdre(nom, ORIGINAL_ABSENT, "rien pour refaire le segment")
                log.error("rattrapage impossible : original absent",
                          extra={"event": cle_du_nom(nom)})
                continue
            d = Descripteur.model_validate_json((self.buffer.a_envoyer / nom).read_bytes())
            entrees = [(self.buffer.racine / m["fichier"], m["debut_s"]) for m in morceaux]
            self._nom_travail = nom
            self._travail = self._atelier.submit(refaire, self.buffer.racine, self.cfg.ffmpeg,
                                                 d, entrees)
            log.info("rattrapage : réencodage depuis l'original", extra={
                "event": cle_du_nom(nom), "morceaux": [m["numero"] for m in morceaux]})
            return

    def _recolter(self) -> None:
        if self._travail is None or not self._travail.done():
            return
        resultat, self._travail = self._travail.result(), None
        if isinstance(resultat, Refait):
            self.buffer.reprendre(resultat.nom, resultat.octets, resultat.sha256)
            log.info("rattrapage : segment refait depuis l'original", extra={
                "event": cle_du_nom(resultat.nom), "octets": resultat.octets})
            return
        echecs = self.buffer.rattrapage_rate(resultat.nom, resultat.erreur, 30.0)
        if echecs >= self.cfg.essais_rattrapage:
            self.buffer.perdre(resultat.nom, RATTRAPAGE_ECHOUE, resultat.erreur)
        log.error("rattrapage : réencodage raté", extra={
            "event": cle_du_nom(resultat.nom), "echecs": echecs, "erreur": resultat.erreur})

    # Originaux

    def _originaux(self) -> None:
        plafond = self.cfg.plafond_originaux
        octets = self.buffer.octets_originaux()
        if octets > plafond:
            cible = plafond * self.cfg.nettoyage_originaux
            for r in self.buffer.originaux_supprimables():
                if octets <= cible:
                    break
                self.buffer.supprimer_original(r["descripteur"])
                octets -= r["octets"]
                log.info("morceau d'original supprimé", extra={
                    "event": r["cle"], "octets": r["octets"]})
        refus = octets > plafond
        if refus != self.refus:
            self.refus = refus
            if refus:
                log.error("espace des originaux plein de morceaux protégés : nouvelles vidéos"
                          " refusées", extra={"octets_originaux": octets, "plafond": plafond})
            else:
                log.warning("espace des originaux de nouveau disponible : nouvelles vidéos"
                            " acceptées", extra={"octets_originaux": octets})

    def _ecrire_etat(self, palier: int) -> None:
        n, octets = self.buffer.backlog()
        etat = {
            "palier": palier,
            "jauge": round(octets / self.cfg.plafond_envoi, 3),
            "en_attente": n, "octets_en_attente": octets,
            "differes": self.buffer.etats().get("differe", 0),
            "octets_originaux": self.buffer.octets_originaux(),
            "refus_nouvelles_videos": self.refus,
        }
        if etat != self._etat_ecrit:
            ecrire_json(self.buffer.racine / ETAT_BUFFER, {**etat, "maj": utc_now()})
            self._etat_ecrit = etat

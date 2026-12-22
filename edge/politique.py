"""Politique adaptative de l'Edge (S3-2, D5) : décider, flux par flux, où se fait le traitement.

Signaux (D5), tous lus sur place, sans sonder le lien :
- autonomie du buffer (signal principal) : temps avant que les octets en attente d'envoi
  atteignent le plafond des paliers, au rythme où ils montent depuis `fenetre_s` (pente des
  moindres carrés). Une file qui se vide a une autonomie infinie. Le lien est aussi « mauvais »
  quand l'envoyeur le voit coupé ou quand un palier de dégradation est actif (S2-3) ;
- retard de traitement, par flux : âge du plus ancien bloc audio qui attend le transcripteur
  (a-transcrire/), à partir de son horodatage `produit` (UTC) ;
- confiance de Whisper, par flux : `logprob` moyen des segments des derniers blocs transcrits de la
  vidéo en cours ; un bloc est « douteux » sous `seuil_douteux`.

Grille de D5, une décision par flux :
- `edge` : Edge à l'aise, tout se fait sur l'Edge ; si le lien est mauvais, les paliers (S2-3)
  s'en chargent déjà ;
- `deport` : Edge débordé et lien bon, le flux devrait être traité au Cloud ;
- `degrade` : Edge débordé et lien mauvais, paliers et retard assumé (limite déclarée).

Stabilité (D5) : chaque signal a deux seuils (hystérésis) et une décision tient au moins
`duree_min_s` avant d'en changer.

Visibilité : chaque changement de décision est journalisé avec les signaux qui l'expliquent, et
l'état courant de chaque flux est écrit dans `politique.json`, à la racine du buffer (écriture
atomique).

Ce que la décision change : `edge` et `degrade` sont appliqués par les paliers (S2-3). `deport`
(#132) : le transcripteur ne lance plus Whisper sur les blocs du flux ; la VAD seule dit s'ils
contiennent de la parole, et ceux qui en contiennent partent comme des brouillons abandonnés, que
le Cloud transcrit à partir de leur audio Opus (#116, #122). Il faut donc que l'audio Opus soit
envoyé (`deport_possible`, c'est-à-dire EDGE_AUDIO_OPUS=true) ; sinon la décision `deport` reste
publiée mais n'est pas appliquée (`applique` = false dans politique.json), car le Cloud n'aurait
rien à transcrire. Le transcripteur lit politique.json avec `flux_deporte`.
Les blocs douteux sont signalés sans action : depuis la révision de D7 (2026-12-04), le Cloud
retranscrit déjà tous les blocs dont il reçoit l'audio.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from common.fichiers import ecrire_json
from common.timeutil import utc_now
from edge import metriques

log = logging.getLogger("edge.politique")

POLITIQUE = "politique.json"
DECISIONS = ("edge", "deport", "degrade")
ACTIONS = {
    "edge": "tout sur l'Edge",
    "deport": "Whisper de l'Edge sauté, transcription au Cloud depuis l'audio Opus",
    "degrade": "paliers de dégradation (S2-3), retard assumé",
}
DEPORT_NON_APPLIQUE = "non appliqué : audio Opus désactivé (EDGE_AUDIO_OPUS=false)"
_VIDEO = re.compile(r"^(?P<flux>.+)-\d{8}-\d{6}$")


@dataclass(frozen=True)
class ConfigPolitique:
    """Seuils de départ, à fixer par la mesure (D5, S6)."""

    retard_haut_s: float = 90.0  # Edge débordé : trois blocs de 30 s en attente
    retard_bas_s: float = 45.0  # de nouveau à l'aise
    autonomie_basse_s: float = 300.0  # lien mauvais : plafond atteint en moins de 5 min
    autonomie_haute_s: float = 600.0  # de nouveau bon
    duree_min_s: float = 60.0  # durée minimale d'une décision
    fenetre_s: float = 60.0  # fenêtre de la pente des octets en attente
    pente_min_s: float = 10.0  # durée d'observation minimale pour estimer une pente
    blocs_confiance: int = 4  # blocs transcrits pris pour la confiance
    seuil_douteux: float = -1.0  # logprob moyen ; -1 est le seuil de rejet de faster-whisper
    periode_s: float = 5.0  # intervalle minimal entre deux évaluations
    deport_possible: bool = False  # EDGE_AUDIO_OPUS : sans audio au Cloud, pas de déport (#132)

    def __post_init__(self) -> None:
        if not 0 <= self.retard_bas_s < self.retard_haut_s:
            raise ValueError("il faut 0 ≤ retard_bas_s < retard_haut_s")
        if not 0 <= self.autonomie_basse_s < self.autonomie_haute_s:
            raise ValueError("il faut 0 ≤ autonomie_basse_s < autonomie_haute_s")
        if self.pente_min_s > self.fenetre_s:
            raise ValueError("pente_min_s doit être au plus fenetre_s")


def flux_de(video: str) -> str:
    """Flux d'une vidéo : son identifiant sans l'horodatage du découpeur (cam1-20261222-091100)."""
    m = _VIDEO.match(video)
    return m.group("flux") if m else video


def _instant(horodatage: str) -> float:
    return datetime.fromisoformat(horodatage.replace("Z", "+00:00")).timestamp()


class Autonomie:
    """Pente des octets en attente sur une fenêtre glissante, et temps avant le plafond."""

    def __init__(self, fenetre_s: float, pente_min_s: float) -> None:
        self.fenetre_s = fenetre_s
        self.pente_min_s = pente_min_s
        self._points: deque[tuple[float, float]] = deque()

    def ajouter(self, maintenant: float, octets: int) -> None:
        self._points.append((maintenant, float(octets)))
        while self._points and maintenant - self._points[0][0] > self.fenetre_s:
            self._points.popleft()

    def pente(self) -> float | None:
        """Octets par seconde (moindres carrés), None si l'observation est trop courte."""
        if len(self._points) < 2 or self._points[-1][0] - self._points[0][0] < self.pente_min_s:
            return None
        n = len(self._points)
        mt = sum(t for t, _ in self._points) / n
        mo = sum(o for _, o in self._points) / n
        var = sum((t - mt) ** 2 for t, _ in self._points)
        return sum((t - mt) * (o - mo) for t, o in self._points) / var

    def secondes(self, octets: int, plafond: int) -> float | None:
        """Temps avant le plafond ; inf si la file ne monte pas ; None si inconnu."""
        p = self.pente()
        if p is None:
            return None
        if octets >= plafond:
            return 0.0
        return math.inf if p <= 0 else (plafond - octets) / p


@dataclass
class EtatFlux:
    decision: str = "edge"
    depuis: float = 0.0
    deborde: bool = False
    raison: str = "démarrage"
    changements: int = 0
    signaux: dict = field(default_factory=dict)


class Politique:
    """Évalue les signaux et tient une décision par flux. Appelée par le fil de l'envoyeur."""

    def __init__(self, racine: Path, cfg: ConfigPolitique | None = None,
                 maintenant: float | None = None) -> None:
        self.racine = racine
        self.cfg = cfg or ConfigPolitique()
        self.autonomie = Autonomie(self.cfg.fenetre_s, self.cfg.pente_min_s)
        self.lien_bon = True
        self.flux: dict[str, EtatFlux] = {}
        self._debut = time.monotonic() if maintenant is None else maintenant
        self._dernier = float("-inf")
        self._ecrit: dict | None = None

    # Signaux

    def retards(self, maintenant_utc: float) -> dict[str, float]:
        """Retard de traitement par flux (s) : âge du plus ancien bloc qui attend Whisper."""
        retards: dict[str, float] = {}
        for chemin in (self.racine / "a-transcrire").glob("*.json"):
            try:
                d = json.loads(chemin.read_text())
                flux, age = flux_de(d["video"]), maintenant_utc - _instant(d["produit"])
            except (OSError, ValueError, KeyError, TypeError):
                continue  # descripteur en cours de déplacement ou illisible : au tour suivant
            retards[flux] = max(retards.get(flux, 0.0), age)
        return retards

    def confiances(self) -> dict[str, dict]:
        """Par flux : logprob moyen des derniers blocs transcrits de la vidéo la plus récente."""
        par_flux: dict[str, Path] = {}
        for dossier in sorted((self.racine / "videos").glob("*/st")):
            par_flux[flux_de(dossier.parent.name)] = dossier  # le dernier nom est le plus récent
        resultat = {}
        for flux, dossier in par_flux.items():
            logprobs, douteux = [], []
            for fichier in sorted(dossier.glob("blk_*.json"))[-self.cfg.blocs_confiance:]:
                try:
                    st = json.loads(fichier.read_text())
                except (OSError, ValueError):
                    continue
                valeurs = [s["logprob"] for s in st.get("segments", [])]
                if not valeurs:
                    continue  # bloc sans voix : rien à juger
                moyenne = sum(valeurs) / len(valeurs)
                logprobs.extend(valeurs)
                if moyenne < self.cfg.seuil_douteux:
                    douteux.append(st.get("bloc"))
            if logprobs:
                resultat[flux] = {"logprob_moyen": round(sum(logprobs) / len(logprobs), 3),
                                  "blocs_douteux": douteux}
        return resultat

    def _lien(self, autonomie_s: float | None, palier: int, lien_coupe: bool) -> bool:
        if lien_coupe or palier > 0:
            return False
        if autonomie_s is None:
            return self.lien_bon  # pas encore assez observé : on garde l'avis précédent
        if self.lien_bon:
            return autonomie_s >= self.cfg.autonomie_basse_s
        return autonomie_s >= self.cfg.autonomie_haute_s

    # Décision

    @staticmethod
    def cible(deborde: bool, lien_bon: bool) -> str:
        if not deborde:
            return "edge"
        return "deport" if lien_bon else "degrade"

    def pret(self, maintenant: float | None = None) -> bool:
        """Vrai si `periode_s` est passée depuis la dernière évaluation."""
        maintenant = time.monotonic() if maintenant is None else maintenant
        return maintenant - self._dernier >= self.cfg.periode_s

    def tour(self, octets_en_attente: int, plafond: int, palier: int, lien_coupe: bool,
             maintenant: float | None = None, maintenant_utc: float | None = None,
             forcer: bool = False) -> dict[str, str]:
        """Une évaluation (au plus une par `periode_s`) ; renvoie la décision de chaque flux."""
        maintenant = time.monotonic() if maintenant is None else maintenant
        if not forcer and not self.pret(maintenant):
            return {f: e.decision for f, e in self.flux.items()}
        self._dernier = maintenant
        maintenant_utc = time.time() if maintenant_utc is None else maintenant_utc

        self.autonomie.ajouter(maintenant, octets_en_attente)
        autonomie_s = self.autonomie.secondes(octets_en_attente, plafond)
        self.lien_bon = self._lien(autonomie_s, palier, lien_coupe)
        retards = self.retards(maintenant_utc)
        confiances = self.confiances()
        for flux in sorted(set(retards) | set(confiances) | set(self.flux)):
            etat = self.flux.setdefault(flux, EtatFlux(depuis=self._debut))
            retard = retards.get(flux, 0.0)
            if etat.deborde:
                etat.deborde = retard > self.cfg.retard_bas_s
            else:
                etat.deborde = retard >= self.cfg.retard_haut_s
            etat.signaux = {
                "retard_s": round(retard, 1),
                "autonomie_s": None if autonomie_s is None else
                ("inf" if math.isinf(autonomie_s) else round(autonomie_s, 1)),
                "lien_bon": self.lien_bon, "palier": palier, "lien_coupe": lien_coupe,
                "octets_en_attente": octets_en_attente,
                **confiances.get(flux, {}),
            }
            self._decider(flux, etat, maintenant)
        for flux, etat in self.flux.items():
            for d in DECISIONS:
                metriques.decision.labels(flux, d).set(1 if etat.decision == d else 0)
        self._ecrire()
        return {f: e.decision for f, e in self.flux.items()}

    def _decider(self, flux: str, etat: EtatFlux, maintenant: float) -> None:
        cible = self.cible(etat.deborde, self.lien_bon)
        if cible == etat.decision or maintenant - etat.depuis < self.cfg.duree_min_s:
            return
        avant = etat.decision
        raison = ("Edge à l'aise" if not etat.deborde else
                  "Edge débordé, lien bon" if self.lien_bon else "Edge débordé, lien mauvais")
        etat.decision, etat.depuis, etat.raison = cible, maintenant, raison
        etat.changements += 1
        metriques.changements_decision.labels(flux, cible).inc()
        log.warning("décision de politique", extra={
            "flux": flux, "decision": cible, "avant": avant, "raison": raison,
            "action": self.action(cible), **etat.signaux})

    def applique(self, decision: str) -> bool:
        """La décision a-t-elle un effet ? Seul `deport` peut ne pas en avoir."""
        return decision != "deport" or self.cfg.deport_possible

    def action(self, decision: str) -> str:
        return ACTIONS[decision] if self.applique(decision) else DEPORT_NON_APPLIQUE

    def _ecrire(self) -> None:
        etat = {flux: {"decision": e.decision, "applique": self.applique(e.decision),
                       "action": self.action(e.decision), "raison": e.raison,
                       "changements": e.changements, "signaux": e.signaux}
                for flux, e in self.flux.items()}
        if etat != self._ecrit:
            ecrire_json(self.racine / POLITIQUE, {"flux": etat, "maj": utc_now()})
            self._ecrit = etat


def lire_politique(racine: Path) -> dict:
    """Contenu de politique.json, ou {} s'il n'existe pas encore."""
    try:
        return json.loads((racine / POLITIQUE).read_text())
    except (OSError, ValueError):
        return {}


def flux_deporte(racine: Path, video: str) -> bool:
    """Le flux de cette vidéo est-il déporté, avec effet ? Lu par le transcripteur (#132).

    politique.json absent, illisible ou sans ce flux : non (tout reste sur l'Edge).
    """
    etat = lire_politique(racine).get("flux", {}).get(flux_de(video), {})
    return etat.get("decision") == "deport" and etat.get("applique") is True


__all__ = ["ACTIONS", "DECISIONS", "DEPORT_NON_APPLIQUE", "POLITIQUE", "ConfigPolitique",
           "Politique", "flux_de", "flux_deporte", "lire_politique"]

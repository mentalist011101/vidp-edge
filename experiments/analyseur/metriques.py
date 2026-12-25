"""Séries Prometheus d'un essai (protocole, point 6) : backlog, CPU, WSS, octets WAN, etc.

`REQUETES` est la liste des exports : le script d'essai l'utilise pour écrire
`metriques/<nom>.json` (réponse brute de `query_range`, pas de 15 s), l'analyse pour les relire.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from experiments.analyseur.essai import PHASES, Essai

PAS_S = 15
REQUETES = {
    "attente_octets": "vidp_edge_attente_octets",
    "attente_elements": "vidp_edge_attente_elements",
    "palier": "vidp_edge_palier",
    "travaux_attente": 'sum by (node) (vidp_cloud_travaux{etat="en_attente"})',
    "changements_decision": "sum by (node, flux) (vidp_edge_changements_decision_total)",
    "envois_deja_recu": 'sum by (node) (vidp_edge_envois_total{issue="deja_recu"})',
    "incertitude_horloge": "vidp:incertitude_delai_edge_cloud_secondes",
    "octets_wan": ("sum by (source, destination) "
                   '(vidp_reseau_octets_envoyes_total{interface!="lo"})'),
    "wss_conteneur": 'sum by (node, name) (container_memory_working_set_bytes{name!=""})',
    "memoire_machine": "node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes",
    "cpu_conteneur": ("sum by (node, name) "
                      '(rate(container_cpu_usage_seconds_total{name!=""}[1m]))'),
    "cpu_machine": 'sum by (node) (rate(node_cpu_seconds_total{mode!="idle"}[1m]))',
    # Arrêts faute de mémoire par conteneur (cAdvisor) : test de charge du Cloud (T5).
    "oom_conteneur": 'sum by (node, name) (container_oom_events_total{name!=""})',
}
HORLOGE_MAX_S = 0.1  # point 9 : au-delà, l'essai est invalide


@dataclass(frozen=True)
class Serie:
    labels: tuple[tuple[str, str], ...]
    t: np.ndarray
    v: np.ndarray

    def label(self, nom: str) -> str | None:
        return dict(self.labels).get(nom)

    def entre(self, debut: float, fin: float) -> np.ndarray:
        return self.v[(self.t >= debut) & (self.t < fin)]


def series(essai: Essai, nom: str) -> list[Serie]:
    """Séries d'un export `query_range` ; [] si l'export manque."""
    brut = essai.metriques.get(nom)
    if not brut:
        return []
    sortie = []
    for r in brut.get("data", {}).get("result", []):
        valeurs = r.get("values", [])
        t = np.array([float(x[0]) for x in valeurs])
        v = np.array([float(x[1]) for x in valeurs])
        sortie.append(Serie(tuple(sorted(r["metric"].items())), t, v))
    return sortie


def hausse(v: np.ndarray) -> float:
    """Hausse d'un compteur sur l'intervalle, remises à zéro comprises (comme `increase`)."""
    if v.size < 2:
        return 0.0
    d = np.diff(v)
    return float(np.where(d < 0, v[1:], d).sum())


def maximum(v: np.ndarray) -> float:
    return float(v.max()) if v.size else math.nan


# --- Grandeurs ----------------------------------------------------------------------------


def backlog(essai: Essai, nom: str) -> dict[str, dict]:
    """Par nœud : maximum, aire (valeur × s) sur la fenêtre, et durée de retour au niveau
    nominal après le retrait de la perturbation (premier échantillon ≤ maximum du nominal)."""
    debut, fin = essai.fenetre
    n_debut, n_fin = essai.phases["nominal"]
    retrait = essai.phases["perturbation"][1]
    sortie = {}
    for s in series(essai, nom):
        dans = (s.t >= debut) & (s.t < fin)
        nominal = s.entre(n_debut, n_fin)
        apres = (s.t >= retrait) & ~np.isnan(s.v)
        retour = None
        if nominal.size:
            ok = np.flatnonzero(apres & (s.v <= nominal.max()))
            retour = float(s.t[ok[0]] - retrait) if ok.size else None
        tt, vv = s.t[dans], s.v[dans]
        aire = float(np.sum((vv[1:] + vv[:-1]) / 2 * np.diff(tt))) if tt.size > 1 else 0.0
        sortie[s.label("node") or "?"] = {"maximum": maximum(s.v[dans]), "aire": aire,
                                          "retour_nominal_s": retour}
    return sortie


def pente_nominale(essai: Essai, nom: str = "travaux_attente") -> float:
    """Pente (par seconde) des travaux en attente au Cloud en régime nominal (point 7)."""
    from experiments.analyseur.stats import pente

    n_debut, n_fin = essai.phases["nominal"]
    for s in series(essai, nom):
        dans = (s.t >= n_debut) & (s.t < n_fin)
        return pente(s.t[dans] - n_debut, s.v[dans])  # temps relatif : pas de bruit numérique
    return math.nan


def changements_par_heure(essai: Essai) -> dict[tuple[str, str], float]:
    """(nœud, flux) → changements de décision par heure de régime nominal (point 11)."""
    n_debut, n_fin = essai.phases["nominal"]
    heures = (n_fin - n_debut) / 3600
    return {(s.label("node") or "?", s.label("flux") or "?"):
            hausse(s.entre(n_debut, n_fin + PAS_S)) / heures
            for s in series(essai, "changements_decision")}


def hausse_par_noeud(essai: Essai, nom: str) -> dict[str, float]:
    """Hausse d'un compteur sur la durée de l'essai (chauffe → vidange), par nœud."""
    debut = essai.phases.get("chauffe", essai.phases["nominal"])[0]
    fin = essai.phases.get("vidange", essai.phases["retour"])[1]
    return {s.label("node") or "?": hausse(s.entre(debut, fin + PAS_S))
            for s in series(essai, nom)}


def incertitude_horloge(essai: Essai) -> dict[str, float]:
    """Par Edge : valeur maximale sur la fenêtre mesurée (rapportée avec chaque latence)."""
    return {s.label("node") or "?": maximum(s.entre(*essai.fenetre))
            for s in series(essai, "incertitude_horloge")}


def octets_wan(essai: Essai) -> dict[str, float]:
    """« source→destination » → octets IP par minute de vidéo produite, du début de la chauffe
    à la fin de la vidange. Minutes de vidéo : du démarrage de la caméra à la fin du retour."""
    debut = essai.phases.get("chauffe", essai.phases["nominal"])[0]
    fin = essai.phases.get("vidange", essai.phases["retour"])[1]
    camera = min(essai.cameras.values()) if essai.cameras else debut
    minutes = (essai.phases["retour"][1] - camera) / 60
    return {f"{s.label('source')}→{s.label('destination')}":
            hausse(s.entre(debut, fin + PAS_S)) / minutes for s in series(essai, "octets_wan")}


def par_phase(essai: Essai, nom: str, stats: tuple[str, ...]) -> dict[str, dict[str, dict]]:
    """Clé (nœud ou nœud/conteneur) → phase → statistiques (`max`, `mediane`, `moyenne`,
    `p95`) d'une jauge (WSS, mémoire, CPU)."""
    calcul = {"max": np.max, "mediane": np.median, "moyenne": np.mean,
              "p95": lambda x: np.percentile(x, 95)}
    sortie: dict[str, dict[str, dict]] = {}
    for s in series(essai, nom):
        cle = "/".join(x for x in (s.label("node"), s.label("name")) if x)
        for phase in PHASES:
            if phase not in essai.phases:
                continue
            x = s.entre(*essai.phases[phase])
            x = x[~np.isnan(x)]
            if x.size:
                sortie.setdefault(cle, {})[phase] = {k: float(calcul[k](x)) for k in stats}
    return sortie

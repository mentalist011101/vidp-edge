"""Statistiques entre essais (protocole, points 7, 8 et 11).

- Percentiles empiriques (`numpy.percentile`, méthode `linear`) ; le p99 n'est rapporté que sur
  au moins 1 000 événements réunis (D10).
- Intervalle à 95 % par **bootstrap par essai entier** : on tire les essais avec remise, on
  réunit leurs événements, on recalcule ; 10 000 tirages, graine fixe. Le minimum et le maximum
  des valeurs par essai sont toujours rapportés à côté (avec 5 essais, l'intervalle est étroit).
- Différence entre deux configurations par **bootstrap par bloc de répétition** : les mêmes
  blocs tirés pour les deux.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

TIRAGES = 10_000
GRAINE = 20261223  # graine des tirages du protocole (point 5), reprise pour le bootstrap
P99_MIN_EVENEMENTS = 1000


def percentile(q: float) -> Callable[[np.ndarray], float]:
    def stat(x: np.ndarray) -> float:
        return float(np.percentile(x, q)) if x.size else math.nan
    stat.__name__ = f"p{q:g}"
    return stat


@dataclass(frozen=True)
class Resume:
    """Statistique sur des essais réunis, son intervalle et l'étendue des valeurs par essai."""

    valeur: float
    bas: float
    haut: float
    min_essai: float
    max_essai: float
    essais: int
    evenements: int
    rapporte: bool = True  # faux pour un p99 sur moins de 1 000 événements

    def ligne(self) -> dict:
        return {"valeur": self.valeur, "ic95_bas": self.bas, "ic95_haut": self.haut,
                "min_essai": self.min_essai, "max_essai": self.max_essai,
                "essais": self.essais, "evenements": self.evenements, "rapporte": self.rapporte}


def bootstrap(par_essai: Sequence[np.ndarray], stat: Callable[[np.ndarray], float],
              tirages: int = TIRAGES, graine: int = GRAINE) -> Resume:
    """Statistique des essais réunis, avec son intervalle par bootstrap par essai entier."""
    essais = [np.asarray(x, dtype=float) for x in par_essai]
    tous = np.concatenate(essais) if essais else np.array([])
    n = len(essais)
    rapporte = not (getattr(stat, "__name__", "") == "p99" and tous.size < P99_MIN_EVENEMENTS)
    if n == 0 or tous.size == 0:
        return Resume(math.nan, math.nan, math.nan, math.nan, math.nan, n, 0, rapporte)
    rng = np.random.default_rng(graine)
    valeurs = np.empty(tirages)
    for i in range(tirages):
        tirage = rng.integers(0, n, n)
        valeurs[i] = stat(np.concatenate([essais[j] for j in tirage]))
    par = [stat(x) for x in essais if x.size]
    return Resume(stat(tous), float(np.nanpercentile(valeurs, 2.5)),
                  float(np.nanpercentile(valeurs, 97.5)), min(par), max(par), n, int(tous.size),
                  rapporte)


@dataclass(frozen=True)
class Difference:
    """Statistique de A − statistique de B, sur les blocs communs, avec son intervalle."""

    valeur: float
    bas: float
    haut: float
    blocs: int

    def ligne(self) -> dict:
        return {"difference": self.valeur, "ic95_bas": self.bas, "ic95_haut": self.haut,
                "blocs": self.blocs}


def difference_par_bloc(a: dict[int, np.ndarray], b: dict[int, np.ndarray],
                        stat: Callable[[np.ndarray], float], tirages: int = TIRAGES,
                        graine: int = GRAINE) -> Difference:
    """Différence de la statistique entre deux configurations (A − B), bootstrap par bloc :
    on tire les blocs avec remise et on calcule la différence sur les mêmes blocs."""
    blocs = sorted(set(a) & set(b))
    if not blocs:
        return Difference(math.nan, math.nan, math.nan, 0)

    def diff(choix: Sequence[int]) -> float:
        return stat(np.concatenate([a[k] for k in choix])) - \
            stat(np.concatenate([b[k] for k in choix]))

    rng = np.random.default_rng(graine)
    valeurs = np.array([diff([blocs[i] for i in rng.integers(0, len(blocs), len(blocs))])
                        for _ in range(tirages)])
    return Difference(diff(blocs), float(np.nanpercentile(valeurs, 2.5)),
                      float(np.nanpercentile(valeurs, 97.5)), len(blocs))


# --- SLO (point 7) ----------------------------------------------------------------------------


def arrondi_superieur(x: float, pas: float) -> float:
    return math.ceil(x / pas) * pas


def slo_segment(nominaux: Sequence[np.ndarray]) -> float:
    """Borne haute de l'IC à 95 % du p99 nominal, × 1,5, arrondie aux 5 s supérieures."""
    return arrondi_superieur(bootstrap(nominaux, percentile(99)).haut * 1.5, 5.0)


def slo_sous_titre(nominaux: Sequence[np.ndarray], pentes: Sequence[float]) -> float | None:
    """Même calcul avec le p95, arrondi aux 30 s supérieures ; None si la file du Cloud n'est
    pas stable en nominal (IC à 95 % de la pente des travaux en attente au-dessus de 0)."""
    if not file_stable(pentes):
        return None
    return arrondi_superieur(bootstrap(nominaux, percentile(95)).haut * 1.5, 30.0)


def file_stable(pentes: Sequence[float]) -> bool:
    """Vrai si l'IC à 95 % (bootstrap par essai) de la pente moyenne contient 0 ou est négatif."""
    if not pentes:
        return False
    r = bootstrap([np.array([p]) for p in pentes], lambda x: float(np.mean(x)))
    return r.bas <= 0


def pente(temps: np.ndarray, valeurs: np.ndarray) -> float:
    """Pente (par seconde) de la droite des moindres carrés ; NaN avec moins de 2 points."""
    ok = ~np.isnan(valeurs)
    if ok.sum() < 2:
        return math.nan
    return float(np.polyfit(temps[ok], valeurs[ok], 1)[0])


# --- Règle de décision des seuils de D5 (point 11) ----------------------------------------


MAX_CHANGEMENTS_PAR_HEURE = 2


def verdict_utilite(diff_hy_moins_ef: Difference, p95_ef: float) -> str:
    """Critère d'utilité (P4, point 11) : p95 de latence 360p de edge-a, perturbation et
    récupération réunies, différence HY − EF. Marge de non-dégradation : max(1 s ; 10 % d'EF).

    - « gain » : IC entièrement sous 0 (HY plus bas, IC qui exclut 0) ;
    - « pire » : IC entièrement au-dessus de la marge ;
    - « non concluant » : IC qui contient à la fois 0 et la marge (texte du point 11) ;
    - « dans la marge » : tous les autres cas (IC qui contient 0 sans atteindre la marge, ou
      au-dessus de 0 sans dépasser entièrement la marge).
    """
    marge = max(1.0, 0.1 * p95_ef)
    d = diff_hy_moins_ef
    if math.isnan(d.bas):
        return "non concluant"
    if d.haut < 0:
        return "gain"
    if d.bas > marge:
        return "pire"
    if d.bas <= 0 and marge <= d.haut:
        return "non concluant"
    return "dans la marge"


def verdict_stabilite(changements_par_heure: Sequence[float]) -> bool:
    """Au plus 2 changements de décision par flux et par heure de régime nominal, sur tous les
    essais HY (chaque valeur : un flux d'un essai)."""
    return bool(changements_par_heure) and max(changements_par_heure) <= MAX_CHANGEMENTS_PAR_HEURE


def decision_d5(stable: bool, utilite: str) -> str:
    """Décision du point 11, à partir des deux critères."""
    if not stable:
        return ("stabilité non tenue : élargir l'hystérésis une fois (retard bas = 30 s, "
                "autonomie haute = 900 s), puis 5 essais HY sur la perturbation en cause")
    return {
        "gain": "seuils de départ retenus",
        "pire": "déport désactivé par défaut (HY pire qu'EF au-delà de la marge)",
        "dans la marge": "déport gardé ; « pas de gain mesurable sur nos machines » rapporté",
        "non concluant": "seuils de départ gardés ; résultat non concluant rapporté",
    }[utilite]

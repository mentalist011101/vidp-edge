"""Plan des essais : modes, perturbations, phases et ordre tiré (protocole, points 2 à 5)."""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field

GRAINE_P1 = 20261223
GRAINE_P4 = 202612231
BLOCS = 5

# Point 2. Les autres variables gardent leur valeur par défaut.
MODES: dict[str, dict[str, str]] = {
    "CO": {"EDGE_TRAITEMENT": "cloud"},
    "EF": {"EDGE_TRAITEMENT": "edge", "EDGE_AUDIO_OPUS": "true",
           "EDGE_POLITIQUE_RETARD_HAUT_S": "1000000000"},
    "HY": {"EDGE_TRAITEMENT": "edge", "EDGE_AUDIO_OPUS": "true"},
}


@dataclass(frozen=True)
class Perturbation:
    code: str
    genre: str  # coupure | debit | charge
    duree_s: float
    debit: str | None = None  # « 10mbit » pour tc netem rate


# Point 3 (priorité 1 et 1 bis).
PERTURBATIONS = {
    "P1": Perturbation("P1", "coupure", 120.0),
    "P2": Perturbation("P2", "debit", 600.0, "10mbit"),
    "P3": Perturbation("P3", "debit", 600.0, "5mbit"),
    "P4": Perturbation("P4", "charge", 600.0),
}

# Point 4 (secondes). Récupération et vidange : durées maximales.
PHASES_S = {"chauffe": 300.0, "nominal": 600.0, "recuperation": 900.0, "retour": 300.0,
            "vidange": 1800.0}

# Point 5 : ordre de la priorité 1, recopié du protocole (vérifié par `tirer`, test).
ORDRE_P1 = {
    1: "HY-P2 CO-P3 EF-P1 HY-P1 CO-P1 EF-P3 EF-P2 CO-P2 HY-P3",
    2: "EF-P1 CO-P2 HY-P1 EF-P3 CO-P3 CO-P1 HY-P2 EF-P2 HY-P3",
    3: "EF-P3 CO-P2 CO-P3 HY-P1 EF-P2 EF-P1 HY-P2 CO-P1 HY-P3",
    4: "CO-P1 EF-P2 EF-P1 CO-P3 HY-P2 HY-P1 HY-P3 CO-P2 EF-P3",
    5: "HY-P3 CO-P2 CO-P3 HY-P1 EF-P1 EF-P3 HY-P2 CO-P1 EF-P2",
}
ORDRE_P4 = {1: "HY-P4 EF-P4", 2: "HY-P4 EF-P4", 3: "EF-P4 HY-P4", 4: "EF-P4 HY-P4",
            5: "EF-P4 HY-P4"}


def tirer(configurations: list[str], graine: int, blocs: int = BLOCS) -> dict[int, list[str]]:
    """Une permutation par bloc avec `random.Random(graine)`, comme au point 5."""
    rng = random.Random(graine)  # noqa: S311 (tirage reproductible, pas de la cryptographie)
    sortie = {}
    for b in range(1, blocs + 1):
        ordre = list(configurations)
        rng.shuffle(ordre)
        sortie[b] = ordre
    return sortie


@dataclass
class Essai:
    """Un essai prévu, tel qu'il est écrit dans `plan.json`."""

    mode: str
    perturbation: str
    bloc: int
    rang: int
    priorite: str = "1"
    phases_s: dict[str, float] = field(default_factory=lambda: dict(PHASES_S))
    graine: int = GRAINE_P1

    @property
    def configuration(self) -> str:
        return f"{self.mode}-{self.perturbation}"

    @property
    def variables(self) -> dict[str, str]:
        return dict(MODES[self.mode])

    def plan(self) -> dict:
        p = PERTURBATIONS[self.perturbation]
        return asdict(self) | {"variables": self.variables, "perturbation_detail": asdict(p),
                               "configuration": self.configuration}


def campagne(priorite: str, echelle: float = 1.0) -> list[Essai]:
    """Essais d'une campagne dans l'ordre du protocole. `echelle` < 1 raccourcit toutes les
    durées (développement seulement : un essai raccourci n'est jamais une mesure)."""
    ordre, graine = {"1": (ORDRE_P1, GRAINE_P1), "1bis": (ORDRE_P4, GRAINE_P4)}[priorite]
    sortie = []
    for bloc, ligne in sorted(ordre.items()):
        for rang, conf in enumerate(ligne.split(), start=1):
            mode, pert = conf.split("-")
            sortie.append(Essai(mode, pert, bloc, rang, priorite,
                                {k: v * echelle for k, v in PHASES_S.items()}, graine))
    return sortie


def duree_perturbation(essai: Essai, echelle: float = 1.0) -> float:
    return PERTURBATIONS[essai.perturbation].duree_s * echelle

"""Lecture d'un dossier d'essai (protocole, point 10), sans rien calculer.

Fichiers lus (les autres sont ignorés) :
- `plan.json` : mode (CO, EF, HY), perturbation (P1…), bloc, rang ;
- `phases.json` : heures UTC des phases, du démarrage des caméras et des commandes ;
- `cloud/<table>.csv` : tables du Cloud (export `COPY … TO STDOUT WITH CSV HEADER`) ;
- `cloud/decodage.csv` : vérification du décodage de chaque segment (point 6) ;
- `<edge>/buffer.sqlite3` : table `elements` du buffer de chaque Edge à la fin de la vidange ;
- `metriques/<nom>.json` : réponses `query_range` de Prometheus ;
- `INVALIDE` : présent si l'essai est invalide (point 9).

Format de `phases.json` (écrit par le script d'essai) :

    {"schema": 1,
     "phases": {"chauffe": ["…Z", "…Z"], "nominal": […], "perturbation": […],
                "recuperation": […], "retour": […], "vidange": […]},
     "cameras": {"edge-a": "…Z"},
     "commandes": [{"t": "…Z", "machine": "edge-a", "commande": "…", "etat": "…"}]}
"""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

PHASES = ("chauffe", "nominal", "perturbation", "recuperation", "retour", "vidange")
FENETRE = ("nominal", "perturbation", "recuperation", "retour")  # fenêtre mesurée (point 4)
TABLES = ("videos", "segments", "sous_titres", "recus", "travaux", "substitutions")
MODES = ("CO", "EF", "HY")


def instant(texte: str) -> float:
    """Horodatage UTC (ISO 8601 « Z » ou sortie de PostgreSQL « +00 ») → secondes epoch."""
    t = texte.strip().replace(" ", "T", 1)
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    elif len(t) >= 3 and t[-3] in "+-" and t[-2:].isdigit():  # « +00 » de PostgreSQL
        t += ":00"
    return datetime.fromisoformat(t).timestamp()


@dataclass
class Essai:
    """Un essai lu sur le disque. Les instants sont en secondes epoch (UTC)."""

    dossier: Path
    mode: str
    perturbation: str
    bloc: int
    phases: dict[str, tuple[float, float]]
    cameras: dict[str, float]
    commandes: list[dict]
    cloud: dict[str, list[dict]]
    buffers: dict[str, list[dict]]  # Edge → lignes de la table `elements`
    decodage: list[dict]
    metriques: dict[str, dict]
    invalide: str | None = None
    plan: dict = field(default_factory=dict)

    @property
    def nom(self) -> str:
        return self.dossier.name

    @property
    def configuration(self) -> str:
        """Mode et perturbation, par exemple « HY-P1 »."""
        return f"{self.mode}-{self.perturbation}"

    def phase(self, t: float) -> str | None:
        """Phase qui contient l'instant t (borne de début incluse), ou None."""
        for nom in PHASES:
            debut, fin = self.phases.get(nom, (None, None))
            if debut is not None and debut <= t < fin:
                return nom
        return None

    @property
    def edges(self) -> tuple[str, ...]:
        """Edge de l'essai : `plan.json` (« edges »), sinon ceux qui ont une caméra."""
        return tuple(self.plan.get("edges") or sorted(self.cameras) or ("edge-a",))

    @property
    def repetition_deux_edges(self) -> bool:
        """Répétition à deux Edge, marquée par le script d'essai dans `plan.json` : chiffres
        non comptés (protocole, point 1, #207)."""
        return bool(self.plan.get("repetition_deux_edges"))

    @property
    def fenetre(self) -> tuple[float, float]:
        return self.phases["nominal"][0], self.phases["retour"][1]


def _csv(chemin: Path) -> list[dict]:
    if not chemin.exists():
        return []
    with chemin.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _sqlite(chemin: Path) -> list[dict]:
    if not chemin.exists():
        return []
    # Lecture seule, sans rien écrire à côté de la copie (données brutes jamais réécrites).
    conn = sqlite3.connect(f"file:{chemin}?mode=ro&immutable=1", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM elements")]
    finally:
        conn.close()


def lire(dossier: Path) -> Essai:
    """Lit un dossier d'essai ; lève ValueError si plan.json ou phases.json est incomplet."""
    plan = json.loads((dossier / "plan.json").read_text())
    brut = json.loads((dossier / "phases.json").read_text())
    if plan.get("mode") not in MODES:
        raise ValueError(f"{dossier.name} : mode inconnu {plan.get('mode')!r}")
    phases = {nom: (instant(d), instant(f)) for nom, (d, f) in brut["phases"].items()}
    manquantes = [p for p in FENETRE if p not in phases]
    if manquantes:
        raise ValueError(f"{dossier.name} : phases absentes {manquantes}")
    invalide = dossier / "INVALIDE"
    return Essai(
        dossier=dossier, mode=plan["mode"], perturbation=plan["perturbation"],
        bloc=int(plan["bloc"]), phases=phases,
        cameras={k: instant(v) for k, v in brut.get("cameras", {}).items()},
        commandes=brut.get("commandes", []),
        cloud={t: _csv(dossier / "cloud" / f"{t}.csv") for t in TABLES},
        buffers={p.parent.name: _sqlite(p) for p in sorted(dossier.glob("*/buffer.sqlite3"))},
        decodage=_csv(dossier / "cloud" / "decodage.csv"),
        metriques={p.stem: json.loads(p.read_text())
                   for p in sorted((dossier / "metriques").glob("*.json"))},
        invalide=invalide.read_text().strip() or "sans raison" if invalide.exists() else None,
        plan=plan,
    )

"""Tableau de bord de la démo (S4-5) : cohérence avec les métriques réellement exposées.

Un tableau qui interroge une métrique renommée reste vide sans erreur : ce test relie chaque
requête aux métriques déclarées dans le code, aux règles de Prometheus et aux exporteurs.
L'essai réel (Grafana qui charge le tableau) est dans tests/e2e/test_tableau_grafana.py.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[1]
GRAFANA = RACINE / "observability" / "grafana"
TABLEAU = json.loads((GRAFANA / "tableaux" / "vidp-demo.json").read_text(encoding="utf-8"))

_spec = importlib.util.spec_from_file_location(
    "energie_grafana", RACINE / "observability" / "energie" / "energie.py")
energie = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = energie
_spec.loader.exec_module(energie)

# Métriques des exporteurs tiers utilisées par le tableau (node_exporter).
TIERCES = {"node_cpu_seconds_total", "node_memory_MemTotal_bytes"}
SUFFIXES = ("_bucket", "_count", "_sum", "_total", "_created")


def panneaux() -> list[dict]:
    return [p for p in TABLEAU["panels"] if p["type"] != "row"]


def requetes(source: str) -> list[str]:
    return [c["expr"] for p in panneaux() for c in p["targets"]
            if c["datasource"]["uid"] == source]


def metriques_declarees() -> set[str]:
    noms: set[str] = set()
    for fichier in ("edge/metriques.py", "cloud/metriques.py", "observability/ebpf/exporteur.py"):
        noms |= set(re.findall(r'"(vidp_[a-z_]+)"', (RACINE / fichier).read_text(encoding="utf-8")))
    regles = yaml.safe_load((RACINE / "observability/prometheus/regles.yml").read_text())
    noms |= {r["record"] for g in regles["groups"] for r in g["rules"]}
    return noms


def metriques_utilisees(expr: str) -> set[str]:
    sans_selecteurs = re.sub(r"\{[^}]*\}", "", expr)
    mots = set(re.findall(r"\b(vidp[:_][a-z_:]+|node_[A-Za-z_]+)\b", sans_selecteurs))
    return mots


def nom_de_base(nom: str) -> str:
    for suffixe in SUFFIXES:
        if nom.endswith(suffixe) and not nom.startswith("node_"):
            return nom.removesuffix(suffixe)
    return nom


def test_chaque_metrique_existe() -> None:
    connues = metriques_declarees() | TIERCES
    inconnues = {m for e in requetes("prometheus") for m in metriques_utilisees(e)
                 if nom_de_base(m) not in connues and m not in connues}
    assert not inconnues, f"métriques absentes du code : {sorted(inconnues)}"


def test_les_themes_de_s4_5_sont_couverts() -> None:
    toutes = " ".join(requetes("prometheus"))
    for attendu in ("vidp_edge_palier", "vidp_edge_attente_octets", "vidp_reseau_octets_envoyes",
                    "vidp_edge_sejour_secondes", "vidp_cloud_reception_delai_secondes",
                    "node_cpu_seconds_total"):
        assert attendu in toutes


def test_sources_de_donnees_provisionnees() -> None:
    sources = yaml.safe_load((GRAFANA / "provisionnement/datasources/vidp.yml").read_text())
    uid = {s["uid"] for s in sources["datasources"]}
    utilisees = {c["datasource"]["uid"] for p in panneaux() for c in p["targets"]}
    assert utilisees <= uid
    assert TABLEAU["templating"]["list"][0]["datasource"]["uid"] in uid


def test_coefficients_energie_ceux_de_energie_py() -> None:
    """L'estimation en direct reprend la formule CCF d'energie.py (processeur moyen)."""
    w_min, w_max = energie.CCF_VCPU_W["moyenne"]
    expr = next(e for p in panneaux() if p["title"].startswith("Puissance")
                for e in [p["targets"][0]["expr"]])
    assert f"({w_min} + ({w_max} - {w_min}) *" in expr
    assert f"/ 1073741824 * {energie.CCF_MEMOIRE_W_PAR_GO}" in expr


def test_disposition() -> None:
    ids = [p["id"] for p in TABLEAU["panels"]]
    assert len(ids) == len(set(ids))
    for p in TABLEAU["panels"]:
        g = p["gridPos"]
        assert g["x"] + g["w"] <= 24, p["title"]
    assert TABLEAU["uid"] == "vidp-demo"
    assert TABLEAU["editable"] is False

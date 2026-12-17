"""Tests de analyse.py (S2-6) : règle appliquée sans ajustement, sur des données fabriquées.

N'utilise que la bibliothèque standard et ne lance ni Docker ni k3d.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "spikes" / "s2-6-banc-k3s" / "analyse.py"
spec = importlib.util.spec_from_file_location("analyse_banc", SCRIPT)
analyse = importlib.util.module_from_spec(spec)
sys.modules["analyse_banc"] = analyse  # requis par dataclass avant exécution
spec.loader.exec_module(analyse)

A0, A1 = "k3d-banc-agent-0", "k3d-banc-agent-1"


def ts(s: float) -> str:
    """Secondes après 2026-12-16T00:00:00Z → horodatage ISO à la milliseconde."""
    return f"2026-12-16T00:{int(s // 60):02d}:{s % 60:06.3f}Z"


def test_ecart_max_compte_les_bornes_de_la_fenetre() -> None:
    assert analyse.ecart_max([10, 16, 22], 4, 28) == 6
    assert analyse.ecart_max([10, 16, 35], 4, 40) == 19
    assert analyse.ecart_max([], 0, 30) == 30


def test_numeros_manquants() -> None:
    assert analyse.numeros_manquants([3, 4, 6, 9]) == [5, 7, 8]
    assert analyse.numeros_manquants([]) == []


def passage(tmp: Path, journaux: dict[str, list[tuple[int, float, str]]],
            pods: list[tuple[float, str, str, int, bool]]) -> Path:
    """Fabrique un passage de coupure : journaux (n, t, uid) par nœud et relevés de pods."""
    config = {"type": "coupure", "valide": True, "agents": [A0, A1], "noeud_coupe": A0,
              "duree_coupure_s": 120, "debut": ts(0), "coupure": ts(60),
              "retablissement": ts(180), "fin": ts(300)}
    (tmp / "config.json").write_text(json.dumps(config))
    for noeud, lignes in journaux.items():
        dossier = tmp / "noeuds" / noeud / "edge"
        dossier.mkdir(parents=True)
        (dossier / "journal.jsonl").write_text("".join(
            json.dumps({"n": n, "ts": ts(t), "pod": uid}) + "\n" for n, t, uid in lignes))
        (dossier / "fichiers.json").write_text(json.dumps(
            {f"{n:06d}": analyse.TAILLE_SEGMENT for n, _, _ in lignes}))
    releves = {}
    for t, noeud, uid, restarts, supprime in pods:
        releves.setdefault(t, []).append({"name": f"p-{uid}", "uid": uid, "app": "producteur",
                                          "node": noeud, "restarts": restarts,
                                          "deleted": supprime})
    (tmp / "pods.jsonl").write_text("".join(json.dumps({"ts": ts(t), "pods": p}) + "\n"
                                            for t, p in sorted(releves.items())))
    return tmp


def regulier(uid: str, de: int = 0, a: int = 300) -> list[tuple[int, float, str]]:
    return [(i, float(t), uid) for i, t in enumerate(range(de, a + 1, 6))]


def test_passage_sans_incident_reussit(tmp_path: Path) -> None:
    d = passage(tmp_path, {A0: regulier("u0"), A1: regulier("u1")},
                [(t, n, u, 0, False) for t in (0, 150, 300) for n, u in ((A0, "u0"), (A1, "u1"))])
    resultat = analyse.analyser_passage(d)
    assert resultat["ok"] is True
    assert all(e["ecart_max_s"] == 6 for e in resultat["edges"])


@pytest.mark.parametrize("defaut", ["trou", "redemarrage", "nouveau_pod", "interruption"])
def test_un_seul_defaut_fait_echouer_le_passage(tmp_path: Path, defaut: str) -> None:
    journal_a0 = regulier("u0")
    restarts_fin = 0
    if defaut == "trou":
        journal_a0 = [e for e in journal_a0 if e[0] != 20]
    elif defaut == "redemarrage":
        restarts_fin = 1
    elif defaut == "nouveau_pod":
        journal_a0 = [(n, t, "u0" if t < 200 else "u0-bis") for n, t, _ in journal_a0]
    elif defaut == "interruption":  # 18 s sans segment : plus de deux segments de 6 s
        journal_a0 = [(n, t + (12 if t >= 120 else 0), u) for n, t, u in journal_a0 if t != 114]
    d = passage(tmp_path, {A0: journal_a0, A1: regulier("u1")},
                [(0, A0, "u0", 0, False), (0, A1, "u1", 0, False),
                 (300, A0, "u0", restarts_fin, False), (300, A1, "u1", 0, False)])
    resultat = analyse.analyser_passage(d)
    assert resultat["ok"] is False
    assert [e["ok"] for e in resultat["edges"]] == [False, True]


def test_verdict_exige_tous_les_passages_et_tous_les_criteres() -> None:
    coupures = [{"type": "coupure", "valide": True, "ok": True, "duree_coupure_s": d}
                for d in [120] * 5 + [900] * 5]
    repos = [{"type": "repos", "valide": True,
              "trafic": {A0: {"kbits": 10.0}, A1: {"kbits": 12.0}},
              "cout": {A0: {"cpu_vcpu": 0.05, "memoire_max_octets": 300 * 2**20}}}
             for _ in range(3)]
    assert analyse.verdict(coupures + repos)["k3s_retenu"] is True
    assert analyse.verdict(coupures[1:] + repos)["k3s_retenu"] is False  # passage manquant
    coupures[3] = coupures[3] | {"ok": False}
    assert analyse.verdict(coupures + repos)["criteres"]["coupures"] is False
    repos[0]["trafic"][A1]["kbits"] = 23.5  # seuil strict, sans marge (P3)
    assert analyse.verdict(repos)["criteres"]["trafic"] is False


def test_passage_invalide_ignore_par_le_verdict() -> None:
    invalide = {"type": "coupure", "valide": False, "ok": False, "duree_coupure_s": 120}
    assert analyse.verdict([invalide])["criteres"]["coupures"] is None

"""Commande d'analyse d'une campagne (experiments/analyseur/rapport.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from experiments.analyseur import rapport as r
from tests.outils_essai import BLOC_S, BOUCLE_S, bornes, ecrire_metriques, fabriquer, matrice

PH = bornes()
P0, P1 = PH["perturbation"]


def coupure(c: float) -> float:
    return P1 - c + 3 if P0 <= c < P1 else 2.0


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    racine = tmp_path_factory.mktemp("campagne") / "runs"
    # pente : dérive des travaux en attente au Cloud (± selon l'essai : file stable).
    for mode, pert, bloc, lat, pente in (("HY", "P1", 1, 2.0, 1e-3), ("HY", "P1", 2, 2.5, -1e-3),
                                         ("EF", "P4", 1, 2.0, 0.0), ("HY", "P4", 1, 1.5, -2e-3),
                                         ("CO", "P1", 1, 3.0, 0.0)):
        dossier = fabriquer(racine / f"{mode}-{pert}_b{bloc}", mode=mode, perturbation=pert,
                            bloc=bloc, latence={"edge-a": lambda c, d=lat: coupure(c) + d - 2})
        debit = {"CO": 2000.0}.get(mode, 1000.0)
        ecrire_metriques(dossier, {
            "travaux_attente": matrice([({"node": "cloud"},
                                         lambda t, k=pente: 2.0 + k * (t - PH["chauffe"][0]))]),
            "octets_wan": matrice([({"source": "edge-a", "destination": "cloud"},
                                    lambda t, k=debit: k * t)]),
            "changements_decision": matrice([({"node": "edge-a", "flux": "C1"},
                                              lambda t: 0.0)]),
        })
    fabriquer(racine / "HY-P1_b3", invalide="perturbation appliquée 3 s en retard")
    # Répétition à deux Edge (point 1, #207) : listée, jamais comptée.
    rep = fabriquer(racine / "HY-P1_b4")
    plan = json.loads((rep / "plan.json").read_text())
    (rep / "plan.json").write_text(json.dumps(plan | {"edges": ["edge-a", "edge-b"],
                                                      "repetition_deux_edges": True}))
    return racine


def test_etape_nominale(runs: Path, tmp_path: Path) -> None:
    sortie = tmp_path / "analyse"
    assert r.main(["nominal", str(runs), "-o", str(sortie), "--tirages", "200"]) == 0
    res = json.loads((sortie / "nominal.json").read_text())
    assert res["valides"] == 5 and res["invalides"][0]["essai"] == "HY-P1_b3"
    assert len(res["invalides"]) == 1
    assert res["repetitions_deux_edges_non_comptees"] == ["HY-P1_b4"]
    assert set(res["nominal"]) == {"CO-P1", "EF-P4", "HY-P1", "HY-P4"}
    hy = res["nominal"]["HY-P1"]["edge-a/360p"]
    assert hy["p95"]["essais"] == 2 and hy["p99"]["rapporte"] is False  # 200 segments
    slo = res["slo_proposes"]
    assert slo["essais_hy"] == 3 and slo["file_cloud_stable"]
    assert slo["segment_s"] == 5.0  # p99 ≤ 2,5 s, × 1,5 → 5 s
    assert slo["sous_titre_s"] == 90.0  # finales à 60 s, × 1,5 = 90
    assert "SLO proposés" in (sortie / "nominal.txt").read_text()


def test_etape_complete_demande_les_slo(runs: Path) -> None:
    with pytest.raises(SystemExit):
        r.main(["complet", str(runs)])


def test_etape_complete(runs: Path, tmp_path: Path) -> None:
    sortie = tmp_path / "analyse"
    assert r.main(["complet", str(runs), "-o", str(sortie), "--slo-segment", "10",
                   "--slo-sous-titre", "90", "--tirages", "200"]) == 0
    res = json.loads((sortie / "complet.json").read_text())
    assert set(res["par_phase"]) == {"nominal", "perturbation", "recuperation", "retour",
                                     "fenetre"}
    essai = next(e for e in res["essais"] if e["essai"] == "HY-P1_b1")
    a = essai["edges"]["edge-a"]
    assert a["temps_de_reprise_s"] == pytest.approx(3.0)
    assert a["pertes"]["360p"]["total"] == 0 and len(a["violations_segment"]) == 1
    assert essai["edges"]["edge-b"]["violations_segment"] == []
    # Décomposition du retard (point 6) : segments produits à la capture, tout le retard est
    # attente et WAN ; par essai et par configuration (essais réunis).
    nominal = a["decomposition_retard"]["360p"]["nominal"]
    assert nominal["edge"]["mediane"] == 0 and nominal["attente_wan"]["mediane"] == 2.0
    conf = res["decomposition_retard"]["HY-P1"]["360p"]["nominal"]
    assert conf["edge"]["n"] == 200 and 2.0 <= conf["attente_wan"]["mediane"] <= 2.5
    assert res["decomposition_parts_deux_horloges"] == ["attente_wan"]
    assert res["volume_evite"]["HY-P1/b1/edge-a"] == pytest.approx(0.5)
    d5 = res["decision_d5"]
    assert d5["difference_p95_360p_hy_moins_ef"]["difference"] < 0
    assert d5["stabilite"] and d5["decision"] == "seuils de départ retenus"
    assert essai["energie"] is None  # sans --machines


def test_constantes() -> None:
    assert BOUCLE_S % BLOC_S == 0

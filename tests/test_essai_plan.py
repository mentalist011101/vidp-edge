"""Plan des essais (experiments/essai/plan.py, protocole points 2 à 5)."""

from __future__ import annotations

from experiments.essai import plan


def test_ordre_p1_recopie_du_tirage() -> None:
    confs = [f"{m}-{p}" for m in ("CO", "EF", "HY") for p in ("P1", "P2", "P3")]
    tirage = plan.tirer(confs, plan.GRAINE_P1)
    # Le tableau du protocole est bien le tirage annoncé (random.Random(20261223)).
    assert {b: " ".join(o) for b, o in tirage.items()} == plan.ORDRE_P1
    p4 = plan.tirer(["EF-P4", "HY-P4"], plan.GRAINE_P4)
    assert {b: " ".join(o) for b, o in p4.items()} == plan.ORDRE_P4


def test_campagnes() -> None:
    p1 = plan.campagne("1")
    assert len(p1) == 45 and p1[0].configuration == "HY-P2" and p1[0].rang == 1
    assert p1[-1].configuration == "EF-P2" and p1[-1].bloc == 5
    p4 = plan.campagne("1bis")
    assert len(p4) == 10 and {e.mode for e in p4} == {"HY", "EF"}
    assert p4[0].graine == plan.GRAINE_P4


def test_variables_des_modes() -> None:
    co, ef, hy = (plan.Essai(m, "P1", 1, 1).variables for m in ("CO", "EF", "HY"))
    assert co == {"EDGE_TRAITEMENT": "cloud"}
    assert ef["EDGE_POLITIQUE_RETARD_HAUT_S"] == "1000000000"
    assert "EDGE_POLITIQUE_RETARD_HAUT_S" not in hy and hy["EDGE_AUDIO_OPUS"] == "true"


def test_plan_json_et_echelle() -> None:
    e = plan.campagne("1", echelle=0.1)[0]
    d = e.plan()
    assert d["configuration"] == "HY-P2" and d["perturbation_detail"]["debit"] == "10mbit"
    assert d["phases_s"]["nominal"] == 60.0

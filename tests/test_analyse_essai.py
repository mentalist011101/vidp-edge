"""Lecture d'un dossier d'essai (experiments/analyseur/essai.py)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from experiments.analyseur.essai import instant, lire
from tests.outils_essai import T0, bornes, fabriquer


def test_instant_iso_et_postgresql() -> None:
    assert instant("2027-01-12T09:00:00.250Z") == pytest.approx(T0 + 0.25)
    assert instant("2027-01-12 09:00:00.250+00") == pytest.approx(T0 + 0.25)
    assert instant("2027-01-12 10:00:00.250+01:00") == pytest.approx(T0 + 0.25)


def test_lire_un_essai(tmp_path: Path) -> None:
    e = lire(fabriquer(tmp_path / "e", mode="EF", perturbation="P2", bloc=3))
    assert (e.mode, e.perturbation, e.bloc, e.configuration) == ("EF", "P2", 3, "EF-P2")
    assert {k: pytest.approx(v) for k, v in e.phases.items()} == bornes()
    assert e.fenetre == (bornes()["nominal"][0], bornes()["retour"][1])
    assert set(e.buffers) == {"edge-a", "edge-b"} and e.invalide is None
    assert len(e.cloud["videos"]) == 2 and e.cloud["segments"]
    assert e.phase(bornes()["perturbation"][0]) == "perturbation"
    assert e.phase(T0 - 1) is None


def test_essai_invalide_garde_sa_raison(tmp_path: Path) -> None:
    e = lire(fabriquer(tmp_path / "e", invalide="horloge : 0,3 s\n"))
    assert e.invalide == "horloge : 0,3 s"


def test_plan_incomplet_refuse(tmp_path: Path) -> None:
    dossier = fabriquer(tmp_path / "e")
    (dossier / "plan.json").write_text(json.dumps({"mode": "XX", "perturbation": "P1",
                                                   "bloc": 1}))
    with pytest.raises(ValueError, match="mode"):
        lire(dossier)

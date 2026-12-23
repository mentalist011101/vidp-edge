"""Séries Prometheus d'un essai (experiments/analyseur/metriques.py, protocole point 6)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from experiments.analyseur import metriques as m
from experiments.analyseur.essai import lire
from tests.outils_essai import T0, bornes, ecrire_metriques, fabriquer, matrice

PH = bornes()
P0, P1 = PH["perturbation"]


def test_hausse_avec_remise_a_zero() -> None:
    assert m.hausse(np.array([1.0, 3.0, 6.0])) == 5.0
    assert m.hausse(np.array([5.0, 7.0, 2.0, 4.0])) == 6.0  # redémarrage : 2 + 2 + 2
    assert m.hausse(np.array([1.0])) == 0.0


def test_grandeurs_depuis_les_exports(tmp_path: Path) -> None:
    dossier = fabriquer(tmp_path / "e")

    def attente(t: float) -> float:  # backlog : monte pendant la coupure, puis se vide en 60 s
        if P0 <= t < P1:
            return 1000.0 * (t - P0)
        if P1 <= t < P1 + 60:
            return 120_000.0 * (1 - (t - P1) / 60)
        return 100.0

    ecrire_metriques(dossier, {
        "attente_octets": matrice([({"node": "edge-a"}, attente),
                                   ({"node": "edge-b"}, lambda t: 100.0)]),
        "travaux_attente": matrice([({"node": "cloud"}, lambda t: 3.0)]),
        "changements_decision": matrice([
            ({"node": "edge-a", "flux": "C1"},
             lambda t: 0.0 if t < PH["nominal"][0] + 100 else 1.0)]),
        "envois_deja_recu": matrice([({"node": "edge-a"}, lambda t: (t - T0) // 60)]),
        "incertitude_horloge": matrice([({"node": "edge-a"},
                                         lambda t: 0.004 if t != P0 else 0.02)]),
        "octets_wan": matrice([({"source": "edge-a", "destination": "cloud"},
                                lambda t: 1000.0 * (t - T0))]),
        "cpu_machine": matrice([({"node": "edge-a"},
                                 lambda t: 1.8 if P0 <= t < P1 else 0.5)]),
    })
    e = lire(dossier)
    b = m.backlog(e, "attente_octets")
    assert b["edge-a"]["maximum"] == pytest.approx(120_000.0)  # au retrait
    assert b["edge-a"]["retour_nominal_s"] == 60.0 and b["edge-b"]["retour_nominal_s"] == 0.0
    assert b["edge-a"]["aire"] > b["edge-b"]["aire"]
    assert m.pente_nominale(e) == pytest.approx(0.0, abs=1e-9)
    assert m.changements_par_heure(e) == {("edge-a", "C1"): pytest.approx(6.0)}  # 1 en 10 min
    assert m.hausse_par_noeud(e, "envois_deja_recu")["edge-a"] == pytest.approx(25.0)  # 25 min
    assert m.incertitude_horloge(e) == {"edge-a": pytest.approx(0.02)}
    minutes = (PH["retour"][1] - T0) / 60
    attendu = 1000.0 * (PH["vidange"][1] - PH["chauffe"][0]) / minutes
    assert m.octets_wan(e)["edge-a→cloud"] == pytest.approx(attendu, rel=0.01)
    cpu = m.par_phase(e, "cpu_machine", ("moyenne", "p95"))
    assert cpu["edge-a"]["perturbation"]["moyenne"] == pytest.approx(1.8)
    assert cpu["edge-a"]["nominal"]["p95"] == pytest.approx(0.5)


def test_export_absent(tmp_path: Path) -> None:
    e = lire(fabriquer(tmp_path / "e"))
    assert m.backlog(e, "attente_octets") == {} and math.isnan(m.pente_nominale(e))
    assert set(m.REQUETES) >= {"attente_octets", "cpu_conteneur", "wss_conteneur"}

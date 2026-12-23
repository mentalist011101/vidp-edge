"""Statistiques entre essais (experiments/analyseur/stats.py, protocole points 7, 8 et 11)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from experiments.analyseur import stats as s


def test_percentile_lineaire_comme_numpy() -> None:
    x = np.array([1.0, 2.0, 3.0, 4.0])
    assert s.percentile(50)(x) == 2.5 and s.percentile(99).__name__ == "p99"
    assert math.isnan(s.percentile(95)(np.array([])))


def test_bootstrap_par_essai_reproductible() -> None:
    rng = np.random.default_rng(0)
    essais = [rng.normal(10 + i, 1, 300) for i in range(5)]
    r1 = s.bootstrap(essais, s.percentile(95), tirages=500)
    r2 = s.bootstrap(essais, s.percentile(95), tirages=500)
    assert r1 == r2  # graine fixe
    assert r1.bas <= r1.valeur <= r1.haut
    assert r1.min_essai < r1.valeur < r1.max_essai + 1
    assert (r1.essais, r1.evenements) == (5, 1500)


def test_p99_non_rapporte_sous_1000_evenements() -> None:
    petit = s.bootstrap([np.arange(100.0)] * 5, s.percentile(99), tirages=50)
    grand = s.bootstrap([np.arange(300.0)] * 5, s.percentile(99), tirages=50)
    assert not petit.rapporte and grand.rapporte
    assert s.bootstrap([np.arange(10.0)], s.percentile(95), tirages=10).rapporte


def test_bootstrap_essai_unique_a_un_intervalle_nul() -> None:
    r = s.bootstrap([np.array([1.0, 2.0, 3.0])], s.percentile(50), tirages=100)
    assert r.bas == r.haut == r.valeur == 2.0


def test_difference_par_bloc_memes_blocs() -> None:
    a = {b: np.full(50, 12.0 + b) for b in range(1, 6)}
    b_ = {b: np.full(50, 10.0 + b) for b in range(1, 6)}
    d = s.difference_par_bloc(a, b_, s.percentile(95), tirages=300)
    # Les mêmes blocs sont tirés des deux côtés : l'écart de 2 s est exact à chaque tirage.
    assert d.valeur == pytest.approx(2.0) and d.bas == pytest.approx(2.0)
    assert d.haut == pytest.approx(2.0) and d.blocs == 5
    assert s.difference_par_bloc(a, {9: np.ones(3)}, s.percentile(95)).blocs == 0


def test_slo_segment_et_arrondis() -> None:
    assert s.arrondi_superieur(12.1, 5) == 15 and s.arrondi_superieur(15.0, 5) == 15
    nominaux = [np.full(300, 4.0) for _ in range(5)]
    assert s.slo_segment(nominaux) == 10.0  # p99 = 4 s, × 1,5 = 6 → 10 s


def test_slo_sous_titre_seulement_si_la_file_est_stable() -> None:
    nominaux = [np.full(100, 70.0) for _ in range(5)]
    assert s.slo_sous_titre(nominaux, [0.01, -0.02, 0.0, 0.01, -0.01]) == 120.0  # 105 → 120
    assert s.slo_sous_titre(nominaux, [0.5, 0.6, 0.4, 0.7, 0.5]) is None


def test_pente() -> None:
    t = np.arange(0.0, 100.0, 15.0)
    assert s.pente(t, 2 * t + 3) == pytest.approx(2.0)
    assert math.isnan(s.pente(np.array([1.0]), np.array([1.0])))


@pytest.mark.parametrize(("bas", "haut", "attendu"), [
    (-3.0, -0.5, "gain"),
    (1.5, 4.0, "pire"),  # marge = max(1 ; 10 % de 10) = 1 s
    (-0.5, 1.5, "non concluant"),
    (-0.5, 0.8, "dans la marge"),
    (0.2, 0.9, "dans la marge"),
    (math.nan, math.nan, "non concluant"),
])
def test_verdict_utilite(bas: float, haut: float, attendu: str) -> None:
    d = s.Difference((bas + haut) / 2, bas, haut, 5)
    assert s.verdict_utilite(d, p95_ef=10.0) == attendu


def test_decision_d5() -> None:
    assert s.verdict_stabilite([0.0, 1.5, 2.0]) and not s.verdict_stabilite([3.0])
    assert not s.verdict_stabilite([])
    assert s.decision_d5(True, "gain") == "seuils de départ retenus"
    assert "désactivé" in s.decision_d5(True, "pire")
    assert "hystérésis" in s.decision_d5(False, "gain")

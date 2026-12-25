"""Tableaux et figures du rapport (experiments/analyseur/sorties.py)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from experiments.analyseur import rapport as r
from experiments.analyseur import sorties as s
from tests.outils_essai import bornes, ecrire_metriques, fabriquer, matrice

PH = bornes()

CHARGE = {
    "test": "charge", "valides": 10, "invalides": [],
    "regle_a": {
        "1F": {"essais": 5, "stable": True, "arrivees_par_min": 2.0, "debit_par_min": 2.0,
               "vcpu_extrapoles": None,
               "pente_par_min": {"valeur": 0.0, "ic95_bas": -0.1, "ic95_haut": 0.1}},
        "2F": {"essais": 5, "stable": False, "arrivees_par_min": 4.0, "debit_par_min": 3.0,
               "vcpu_extrapoles": 2.67,
               "pente_par_min": {"valeur": 1.0, "ic95_bas": 0.9, "ic95_haut": 1.1}}},
    "regle_b": {"flux": "C1", "variante": "360p", "decide": True, "p95_1F_s": 0.31,
                "marge_s": 1.0, "verdict": "protégée",
                "difference_2F_moins_1F": {"difference": 0.2, "ic95_bas": 0.18,
                                           "ic95_haut": 0.22, "blocs": 5}},
    "regle_b_480p_rapporte": {"flux": "C1", "variante": "480p", "decide": False,
                              "p95_1F_s": 0.51, "marge_s": 1.0, "verdict": "protégée",
                              "difference_2F_moins_1F": {"difference": 0.2, "ic95_bas": 0.1,
                                                         "ic95_haut": 0.3, "blocs": 5}},
}


@pytest.fixture(scope="module")
def analyse(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Vraie sortie de l'étape `complet` sur une petite campagne générée."""
    racine = tmp_path_factory.mktemp("campagne")
    runs = racine / "runs"
    for mode, pert, bloc, lat in (("HY", "P1", 1, 2.0), ("HY", "P1", 2, 2.5),
                                  ("EF", "P1", 1, 2.2), ("CO", "P1", 1, 3.0),
                                  ("EF", "P4", 1, 2.0), ("HY", "P4", 1, 1.5)):
        dossier = fabriquer(runs / f"{mode}-{pert}_b{bloc}", mode=mode, perturbation=pert,
                            bloc=bloc, latence={"edge-a": lambda c, d=lat: d})
        debit = {"CO": 2e6}.get(mode, 1e6)
        ecrire_metriques(dossier, {
            "attente_octets": matrice([({"node": "edge-a"},
                                        lambda t: 5e6 if PH["perturbation"][0] <= t
                                        < PH["recuperation"][0] else 1e5)]),
            "octets_wan": matrice([({"source": "edge-a", "destination": "cloud"},
                                    lambda t, k=debit: k * (t - PH["chauffe"][0]) / 60)]),
        })
    fabriquer(runs / "HY-P1_b3", invalide="perturbation appliquée 3 s en retard")
    assert r.main(["complet", str(runs), "--slo-segment", "15", "--tirages", "50"]) == 0
    (racine / "analyse" / "charge.json").write_text(json.dumps(CHARGE))
    return racine


def test_tableaux_par_scenario(analyse: Path) -> None:
    resultat = json.loads((analyse / "analyse" / "complet.json").read_text())
    assert s.configurations(resultat) == ["CO-P1", "EF-P1", "HY-P1", "EF-P4", "HY-P4"]
    lat = s.tableau_latence(resultat)
    assert lat.lignes[0][:3] == ["P1", "CO", "360p"]
    assert all("[" in ligne[4] for ligne in lat.lignes)  # p95 avec son intervalle
    res = {tuple(x[:2]): x for x in s.tableau_resilience(resultat).lignes}
    assert res["P1", "HY"][2] == "2"  # deux essais valides, l'invalide est exclu
    assert res["P1", "HY"][8] == "5,0 (5,0–5,0)"  # backlog max en Mo
    reseau = {tuple(x[:2]): x for x in s.tableau_reseau(resultat).lignes}
    assert reseau["P1", "CO"][3] == "référence"
    assert reseau["P1", "EF"][2].startswith("1,09")  # Mo par minute de vidéo produite
    assert reseau["P1", "EF"][3].startswith("50,0")  # moitié du volume de CO
    assert s.tableau_d5(resultat).lignes  # HY-P4 et EF-P4 présents


def test_commande_ecrit_tableaux_et_figures(analyse: Path) -> None:
    runs = analyse / "runs"
    assert r.main(["sorties", str(runs)]) == 0
    dossier = analyse / "analyse" / "rapport"
    md = (dossier / "tableaux.md").read_text()
    for titre in ("Latence de l'événement au résultat", "Résilience par scénario",
                  "Réseau : octets WAN", "Décomposition du retard", "règle A", "règle B"):
        assert titre in md
    assert "Essais valides : 6 ; invalides : 1." in md
    with (dossier / "charge_regle_a.csv").open(encoding="utf-8") as f:
        lignes = list(csv.reader(f))
    assert lignes[2][:4] == ["2F", "5", "1,00 [0,90 ; 1,10]", "instable"]
    for image in ("latence_p95.png", "latence_par_phase_360p.png", "temps_de_reprise.png",
                  "octets_wan.png", "decomposition_retard.png", "charge.png", "backlog.png"):
        contenu = (dossier / image).read_bytes()
        assert contenu[:8] == b"\x89PNG\r\n\x1a\n" and len(contenu) > 5000, image


def test_charge_seule_et_dossier_vide(tmp_path: Path) -> None:
    (tmp_path / "charge.json").write_text(json.dumps(CHARGE))
    fait = s.produire(tmp_path)
    assert fait["tableaux"] == ["charge_regle_a", "charge_regle_b"]
    assert fait["figures"] == ["charge.png"]
    with pytest.raises(FileNotFoundError):
        s.produire(tmp_path / "vide")


def test_formats() -> None:
    assert s.scenario("HY-P1") == ("P1", "HY")
    assert s._ic({"valeur": 1.25, "ic95_bas": 1.0, "ic95_haut": 1.5}) == "1,2 [1,0 ; 1,5]"
    assert s._ic({"valeur": 9.0, "ic95_bas": 8, "ic95_haut": 10, "rapporte": False}) \
        == "non rapporté (< 1 000)"
    assert s._med_etendue([None, 3.0, 1.0, 2.0], 0) == "2 (1–3)"
    assert s._med_etendue([None]) == "—"

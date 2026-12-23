"""Résultat utile et WER par boucle (experiments/analyseur/utile.py, protocole point 6)."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from experiments.analyseur import utile as u
from experiments.analyseur.essai import lire
from tests.outils_essai import BLOC_S, BOUCLE_S, T0, bornes, fabriquer

PH = bornes()
# Référence synthétique : un mot par bloc de la boucle (6 blocs de 30 s dans 180 s).
MOTS = ["un", "deux", "trois", "quatre", "cinq", "six"]
REFS = {"C1": " ".join(MOTS), "C6": " ".join(MOTS)}


def parfait(node: str, bloc: int) -> list[dict]:
    """La réplique du bloc dit le mot attendu à cette position de la boucle."""
    debut = bloc * BLOC_S
    return [{"debut_s": debut + 5, "fin_s": debut + 10,
             "texte": MOTS[int(debut % BOUCLE_S // BLOC_S)], "logprob": -0.1}]


def test_normalisation_et_references_de_s0_1_ter() -> None:
    assert u.normaliser("Bonjour, l'École 28 !") == "bonjour l école vingt huit"
    refs = u.references()
    assert {"C1", "C6"} <= set(refs) and "Vidp-edge" in refs["C1"]
    assert u.wer("un deux trois", "un deux") == pytest.approx(1 / 3)


def test_wer_par_boucle_complete(tmp_path: Path) -> None:
    e = lire(fabriquer(tmp_path / "e", repliques=parfait))
    bs = u.boucles(e, "edge-a", refs=REFS)
    debut, fin = e.fenetre
    # Boucles complètes entièrement dans la fenêtre : de 60 s (début du nominal) à 1380 s.
    assert [b.indice for b in bs] == list(range(1, 7))
    assert all(debut <= b.debut and b.fin <= fin for b in bs)
    assert all(b.wer == 0.0 and b.mots == 6 for b in bs)


def test_boucle_sans_texte_a_un_wer_de_100(tmp_path: Path) -> None:
    def trou(node: str, bloc: int) -> list[dict]:
        return [] if 12 <= bloc < 18 else parfait(node, bloc)  # boucle 2 muette
    bs = u.boucles(lire(fabriquer(tmp_path / "e", repliques=trou)), "edge-a", refs=REFS)
    assert {b.indice: b.wer for b in bs}[2] == 1.0
    assert {b.indice: b.wer for b in bs}[3] == 0.0


def test_segments_utiles(tmp_path: Path) -> None:
    dossier = fabriquer(tmp_path / "e", repliques=parfait)
    chemin = dossier / "cloud" / "decodage.csv"
    lignes = list(csv.DictReader(chemin.open()))
    lignes[0]["decodable"] = "false"  # edge-a 360p 0
    lignes[3]["duree_s"] = "4.0"  # edge-a 480p 1
    u.ecrire_decodage(chemin, lignes)
    segs = u.segments_utiles(lire(dossier), "edge-a")
    assert not segs[("360p", 0)] and not segs[("480p", 1)] and segs[("360p", 1)]
    dernier = max(n for (v, n) in segs if v == "360p")
    assert segs[("360p", dernier)]


def test_empreinte_differente_sauf_en_cloud_only(tmp_path: Path) -> None:
    for mode, attendu in (("HY", False), ("CO", True)):
        dossier = fabriquer(tmp_path / mode, mode=mode)
        chemin = dossier / "cloud" / "segments.csv"
        lignes = list(csv.DictReader(chemin.open()))
        lignes[0]["sha256"] = "autre"
        with chemin.open("w", newline="") as f:
            w = csv.DictWriter(f, list(lignes[0]))
            w.writeheader()
            w.writerows(lignes)
        assert u.segments_utiles(lire(dossier), "edge-a")[("360p", 0)] is attendu


def test_blocs_et_extraits_utiles(tmp_path: Path) -> None:
    def mauvais(node: str, bloc: int) -> list[dict]:
        return [{"debut_s": 0 + bloc * BLOC_S + 5, "fin_s": bloc * BLOC_S + 10,
                 "texte": "faux", "logprob": -1}] if 18 <= bloc < 24 else parfait(node, bloc)
    e = lire(fabriquer(tmp_path / "e", repliques=mauvais))
    bs = u.boucles(e, "edge-a", refs=REFS)
    blocs = u.blocs_utiles(e, "edge-a", bs)
    assert blocs[18] is False and blocs[12] is True
    assert blocs[0] is None  # chauffe : hors d'une boucle complète de la fenêtre
    x = u.extraits_utiles(e, "edge-a", bs)
    debut, fin = e.fenetre
    assert x.positions == int((fin - debut) // 6)
    # Boucle 3 (blocs 18 à 23) fausse : 30 positions perdues. Avant la première boucle
    # complète (60 → 180 s) et après la dernière (1260 → 1380 s), le WER n'est pas évaluable.
    assert x.utiles == x.positions - 30 - x.non_evaluables
    assert x.non_evaluables == int((T0 + BOUCLE_S - debut) // 6) + int(
        (fin - (T0 + 7 * BOUCLE_S)) // 6)

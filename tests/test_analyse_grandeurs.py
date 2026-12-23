"""Grandeurs d'un essai (experiments/analyseur/grandeurs.py, protocole point 6)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pytest

from experiments.analyseur import grandeurs as g
from experiments.analyseur.essai import lire
from tests.outils_essai import BLOC_S, SEG_S, T0, bornes, fabriquer

PH = bornes()
P0, P1 = PH["perturbation"]


def coupure(c: float) -> float:
    """Latence d'un segment : 2 s, sauf pendant la coupure où tout arrive 3 s après."""
    return P1 - c + 3 if P0 <= c < P1 else 2.0


@pytest.fixture(scope="module")
def essai(tmp_path_factory: pytest.TempPathFactory) -> g.Essai:
    return lire(fabriquer(tmp_path_factory.mktemp("e") / "e", latence={"edge-a": coupure}))


def test_latence_capture_a_la_fin_de_l_element(essai: g.Essai) -> None:
    evts = g.evenements(essai)
    s = next(e for e in evts if (e.node, e.type, e.numero) == ("edge-a", "360p", 0))
    assert s.capture == pytest.approx(T0 + SEG_S)  # debut + debut_s + duree_s
    assert s.latence == pytest.approx(2.0)
    f = next(e for e in evts if (e.node, e.type, e.numero) == ("edge-b", "finale", 0))
    assert f.capture == pytest.approx(T0 + BLOC_S) and f.latence == pytest.approx(60.0)


def test_evenements_rattaches_a_leur_phase(essai: g.Essai) -> None:
    phases = g.par_phase(essai, g.evenements(essai))
    assert set(phases) == {"nominal", "perturbation", "recuperation", "retour"}
    assert all(essai.phase(e.capture) == "perturbation" for e in phases["perturbation"])
    # La chauffe (60 s : 10 segments par variante et par Edge) est exclue.
    assert not any(e.capture < PH["nominal"][0] for p in phases.values() for e in p)
    pert_a = [e for e in phases["perturbation"] if e.node == "edge-a" and e.type == "360p"]
    assert max(e.latence for e in pert_a) == pytest.approx(P1 - P0 + 3)  # capturé à P0


def test_retard_en_dents_de_scie_puis_rattrapage(essai: g.Essai) -> None:
    serie = g.retard(essai, "edge-a", *PH["nominal"])
    assert np.nanmin(serie) == pytest.approx(2.0) and np.nanmax(serie) == pytest.approx(7.0)
    pendant = g.retard(essai, "edge-a", P1 - 1, P1)
    assert pendant[0] == pytest.approx(P1 - 1 - P0 + 2, abs=SEG_S)  # rien reçu depuis P0
    temoin = g.retard(essai, "edge-b", P0, P1)
    assert np.nanmax(temoin) == pytest.approx(6.0)  # edge-b (latence 1 s) pas perturbé


def test_temps_de_reprise(essai: g.Essai) -> None:
    assert g.temps_de_reprise(essai, "edge-a") == pytest.approx(3.0)
    assert g.temps_de_reprise(essai, "edge-b") == pytest.approx(0.0)


def test_fenetres_nominales_et_limite_de_14_min(essai: g.Essai) -> None:
    n_debut, n_fin = PH["nominal"]
    maxima = g._max_glissant(g.retard(essai, "edge-a", n_debut, n_fin + 1), 60)
    assert maxima.size == 541  # fenêtres de 60 s entièrement dans 10 min de nominal


def test_non_repris_si_le_retard_ne_redescend_pas(tmp_path: Path) -> None:
    def jamais(c: float) -> float | None:
        return None if c >= P0 else 2.0  # plus rien n'arrive après la coupure
    e = lire(fabriquer(tmp_path / "e", latence={"edge-a": jamais}))
    assert g.temps_de_reprise(e, "edge-a") is None


def test_pertes_par_variante(tmp_path: Path) -> None:
    def trou(c: float) -> float | None:
        return None if c == T0 + 40 * SEG_S else 2.0  # segment 39 jamais reçu
    dossier = fabriquer(tmp_path / "e", latence={"edge-a": trou})
    conn = sqlite3.connect(dossier / "edge-a" / "buffer.sqlite3")
    conn.execute("UPDATE elements SET etat = 'perdu', raison = 'empreinte'"
                 " WHERE numero = 39 AND variante = '480p'")
    conn.commit()
    conn.close()
    p = g.pertes(lire(dossier))
    assert p[("edge-a", "360p")].total == 1 and p[("edge-a", "360p")].non_livres == 1
    assert p[("edge-a", "480p")].perdus == {"empreinte": 1}
    assert p[("edge-b", "360p")].total == 0 and p[("edge-a", "video")].total == 0
    assert all(x.confirmes_absents == 0 for x in p.values())


def test_finales_manquantes_sans_le_bloc_coupe(tmp_path: Path) -> None:
    def sans_finale(fin: float) -> float | None:
        return None if fin == T0 + 3 * BLOC_S else 60.0  # bloc 2 sans finale
    e = lire(fabriquer(tmp_path / "e", latence_st=sans_finale))
    manquantes, remarque = g.finales_manquantes(e, "edge-a")
    assert manquantes == [2] and remarque is None
    # Bloc jamais connu (ni buffer ni Cloud, comme en Cloud-only) : attendu quand même.
    e2 = lire(fabriquer(tmp_path / "e2", manquent_buffer=frozenset({("edge-b", 5)})))
    assert g.finales_manquantes(e2, "edge-b")[0] == [5]


def test_episodes_de_violation(essai: g.Essai) -> None:
    evts = [e for e in g.evenements(essai) if e.node == "edge-a" and e.type == "360p"]
    episodes = g.episodes_de_violation(evts, slo_s=10.0, debut=PH["nominal"][0],
                                       fin=PH["retour"][1])
    assert len(episodes) == 1
    debut, fin = episodes[0]
    # Premier segment en retard : capturé quand sa latence dépasse 10 s (P1 − c + 3 > 10).
    assert P0 <= debut < P1 and P1 <= fin <= P1 + 60 + SEG_S
    assert g.episodes_de_violation(evts, slo_s=1000.0, debut=P0, fin=P1) == []


def test_part_480p_remplace(essai: g.Essai) -> None:
    assert g.part_480p_remplace(essai, "edge-a") == 0.0


def _essai_decoupe(mode: str, traitement: str, segments: list[dict], recus: list[dict],
                   finales: list[dict]) -> g.Essai:
    """Essai minimal : une vidéo de edge-a qui commence à T0, régime nominal de 10 min."""
    from tests.outils_essai import pg

    def lignes(xs: list[dict]) -> list[dict]:
        return [{k: pg(v) if k in ("produit", "recu") else v for k, v in x.items()}
                for x in xs]

    return g.Essai(
        dossier=Path("."), mode=mode, perturbation="P1", bloc=1,
        phases={"nominal": (T0, T0 + 600), "perturbation": (T0 + 600, T0 + 720),
                "recuperation": (T0 + 720, T0 + 780), "retour": (T0 + 780, T0 + 840)},
        cameras={"edge-a": T0}, commandes=[],
        cloud={"videos": [{"id": "1", "node": "edge-a", "video": "cam", "debut": pg(T0),
                           "traitement": traitement}],
               "segments": lignes(segments), "recus": lignes(recus),
               "sous_titres": lignes(finales), "travaux": [], "substitutions": []},
        buffers={}, decodage=[], metriques={})


def test_decomposition_edge_first() -> None:
    # Segment : produit 1 s après la capture (fin à 6 s), reçu 2 s plus tard. Bloc : Opus produit
    # 2 s après la fin du bloc, reçu 3 s plus tard, version finale 45 s après l'Opus.
    e = _essai_decoupe("HY", "edge", [
        {"video_id": "1", "variante": "360p", "numero": 0, "debut_s": 0, "duree_s": 6,
         "produit": T0 + 7, "recu": T0 + 9},
        {"video_id": "1", "variante": "480p", "numero": 0, "debut_s": 0, "duree_s": 6,
         "produit": T0 + 7, "recu": T0 + 99}],
        [{"video_id": "1", "variante": "opus", "numero": 0, "debut_s": 0, "duree_s": 30,
          "produit": T0 + 32, "recu": T0 + 35}],
        [{"video_id": "1", "bloc": 0, "version": "finale", "debut_s": 0, "duree_s": 30,
          "recu": T0 + 80},
         {"video_id": "1", "bloc": 0, "version": "brouillon", "debut_s": 0, "duree_s": 30,
          "recu": T0 + 40}])
    seg, fin = sorted(g.decomposition(e), key=lambda d: d.type)
    assert (seg.type, fin.type) == ("360p", "finale")
    assert (seg.edge, seg.attente_wan, seg.cloud) == pytest.approx((1, 2, None))
    assert (fin.edge, fin.attente_wan, fin.cloud) == pytest.approx((2, 3, 45))
    # La somme des parts redonne la latence.
    assert fin.edge + fin.attente_wan + fin.cloud == pytest.approx(80 - 30)
    res = g.resume_decomposition(e)
    assert res["finale"]["nominal"]["cloud"] == {"n": 1, "mediane": 45.0, "p95": 45.0}
    assert "cloud" not in res["360p"]["nominal"]


def test_decomposition_cloud_only_morceaux_couvrants() -> None:
    # Morceaux [0, 4), [4, 10), [10, 30) ; le premier arrive après le deuxième (réessai).
    morceaux = [
        {"video_id": "1", "variante": "original", "numero": 0, "debut_s": 0, "duree_s": 4,
         "produit": T0 + 4.5, "recu": T0 + 12},
        {"video_id": "1", "variante": "original", "numero": 1, "debut_s": 4, "duree_s": 6,
         "produit": T0 + 10.2, "recu": T0 + 11},
        {"video_id": "1", "variante": "original", "numero": 2, "debut_s": 10, "duree_s": 20,
         "produit": T0 + 30.5, "recu": T0 + 31}]
    e = _essai_decoupe("CO", "cloud", [
        {"video_id": "1", "variante": "360p", "numero": 0, "debut_s": 0, "duree_s": 6,
         "produit": T0 + 19, "recu": T0 + 20}], morceaux,
        [{"video_id": "1", "bloc": 0, "version": "finale", "debut_s": 0, "duree_s": 30,
          "recu": T0 + 100}])
    seg, fin = sorted(g.decomposition(e), key=lambda d: d.type)
    # Segment [0, 6) : morceaux 0 et 1. Dernier produit à 10,2 s, dernier reçu à 12 s (le 0).
    assert (seg.edge, seg.attente_wan, seg.cloud) == pytest.approx((4.2, 1.8, 8))
    assert seg.edge + seg.attente_wan + seg.cloud == pytest.approx(20 - 6)
    # Bloc [0, 30) : les trois morceaux, dernier produit à 30,5 s, dernier reçu à 31 s.
    assert (fin.edge, fin.attente_wan, fin.cloud) == pytest.approx((0.5, 0.5, 69))
    # Un trou dans les morceaux : pas de découpe (le Cloud n'avait pas tout).
    e.cloud["recus"] = [r for r in e.cloud["recus"] if r["numero"] != 1]
    assert [d.type for d in g.decomposition(e)] == []


def test_decomposition_seulement_l_edge_demande() -> None:
    e = _essai_decoupe("HY", "edge", [
        {"video_id": "1", "variante": "360p", "numero": 0, "debut_s": 0, "duree_s": 6,
         "produit": T0 + 7, "recu": T0 + 9}], [], [])
    assert len(g.decomposition(e, "edge-a")) == 1 and g.decomposition(e, "edge-b") == []

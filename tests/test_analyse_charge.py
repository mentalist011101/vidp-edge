"""Test de charge du Cloud à deux flux (experiments/analyseur/charge.py, T5)."""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest

from experiments.analyseur import charge as ch
from experiments.analyseur import rapport as r
from experiments.analyseur import stats as st
from tests.outils_essai import fabriquer, iso, pg

T0 = 1_798_106_700.0  # début de la charge (2026-12-24T10:45:00Z)
CHAUFFE, CHARGE, VOL = (T0 - 300, T0), (T0, T0 + 1200), (T0 + 1200, T0 + 1500)
TIRAGES = 300
VIDEOS = {"C1": ("1", "c1-loop"), "C6": ("2", "c6-loop")}


def _csv(chemin: Path, lignes: list[dict]) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with chemin.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(lignes[0]) if lignes else ["vide"])
        w.writeheader()
        w.writerows(lignes)


def essai(racine: Path, conf: str, paire: int, envoi_360p: float = 0.3,
          calcul_s: float = 20.0, retard_s: float = 0.0, invalide: str | None = None,
          metriques: dict | None = None) -> Path:
    """Essai synthétique : segments toutes les 6 s, blocs toutes les 30 s par flux, un seul
    worker qui retranscrit un bloc en `calcul_s` secondes."""
    d = racine / f"20261224T{paire:02d}0000Z_charge-{conf}_p{paire}"
    d.mkdir(parents=True)
    (d / "plan.json").write_text(json.dumps({"test": "charge", "configuration": conf,
                                             "paire": paire}))
    (d / "phases.json").write_text(json.dumps({"phases": {
        "chauffe": [iso(CHAUFFE[0]), iso(CHAUFFE[1])], "charge": [iso(CHARGE[0]),
                                                                    iso(CHARGE[1])],
        "vol": [iso(VOL[0]), iso(VOL[1])]}}))
    flux = ("C1",) if conf == "1F" else ("C1", "C6")
    envois, segments, blocs = [], [], []
    for f in flux:
        vid, nom = VIDEOS[f]
        for n in range(int((VOL[1] - CHAUFFE[0]) // 6)):
            prevu = CHAUFFE[0] + 6 * (n + 1)
            for v, duree in (("360p", envoi_360p), ("480p", envoi_360p + 0.2)):
                debut = prevu + (retard_s if n == 10 else 0.0)
                envois.append({"cle": f"edge-a/{nom}/{n}/{v}", "flux": f, "variante": v,
                               "prevu": iso(prevu), "debut": iso(debut),
                               "fin": iso(debut + duree), "statut": "201"})
                segments.append({"video_id": vid, "variante": v, "numero": n,
                                 "recu": pg(debut + 0.5)})
        blocs += [CHAUFFE[0] + 30 * (k + 1) for k in range(int((VOL[1] - CHAUFFE[0]) // 30))]
    travaux, libre = [], 0.0
    for i, cree in enumerate(sorted(blocs)):
        pris = max(cree, libre)
        libre = pris + calcul_s
        travaux.append({"type": "retranscription", "cle": f"b{i}", "cree": pg(cree),
                        "pris": pg(pris) if pris < VOL[1] else "",
                        "fini": pg(libre) if libre < VOL[1] else ""})
    travaux.append({"type": "cloud-only", "cle": "x", "cree": pg(T0), "pris": "", "fini": ""})
    _csv(d / "injecteur.csv", envois)
    _csv(d / "cloud" / "segments.csv", segments)
    _csv(d / "cloud" / "travaux.csv", travaux)
    _csv(d / "cloud" / "videos.csv", [{"id": VIDEOS[f][0], "node": "edge-a",
                                       "video": VIDEOS[f][1]} for f in ("C1", "C6")])
    if invalide:
        (d / "INVALIDE").write_text(invalide)
    if metriques:
        (d / "metriques").mkdir()
        for nom, contenu in metriques.items():
            (d / "metriques" / f"{nom}.json").write_text(json.dumps(contenu))
    return d


def serie(labels: dict, f: Callable[[float], float]) -> dict:
    t = np.arange(CHAUFFE[0], VOL[1] + 1, 15.0)
    return {"data": {"result": [{"metric": labels, "values": [[x, str(f(x))] for x in t]}]}}


def test_file_debit_et_envois_d_un_essai(tmp_path: Path) -> None:
    # 2F : 4 blocs par minute arrivent, un worker en finit 3 (20 s par bloc) : la file grossit
    # d'environ 1 bloc par minute.
    e = ch.lire(essai(tmp_path, "2F", 1, calcul_s=20.0))
    assert e.minutes == 20
    assert ch.pente_file(e) == pytest.approx(1.0, abs=0.1)
    d = ch.debit(e)
    assert d["arrivees_par_min"] == pytest.approx(4.0, abs=0.1)
    assert d["debit_par_min"] == pytest.approx(3.0, abs=0.1)
    assert d["calcul_median_s"] == pytest.approx(20.0)
    assert ch.durees_envoi(e, "C1", "360p") == pytest.approx(np.full(200, 0.3))
    assert ch.delais_inscription(e, "C6", "480p") == pytest.approx(np.full(200, 0.5))
    # 1F : 2 blocs par minute, 3 possibles : la file reste vide.
    un = ch.lire(essai(tmp_path, "1F", 1, calcul_s=20.0))
    assert ch.pente_file(un) == pytest.approx(0.0, abs=1e-9)
    assert ch.par_essai(un)["envoi_s"].keys() == {"C1/360p", "C1/480p"}


def test_regles_a_et_b_sur_cinq_paires(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    for p in range(1, 6):
        essai(runs, "1F", p, envoi_360p=0.3 + 0.01 * p)
        essai(runs, "2F", p, envoi_360p=0.5 + 0.01 * p)  # +0,2 s : sous la marge de 1 s
    res = ch.analyser(runs, TIRAGES)
    assert res["valides"] == 10 and res["paires_completes"] == [1, 2, 3, 4, 5]
    a1, a2 = res["regle_a"]["1F"], res["regle_a"]["2F"]
    assert a1["stable"] and a1["vcpu_extrapoles"] is None
    assert not a2["stable"] and a2["pente_par_min"]["ic95_bas"] > 0
    # 2 vCPU × 4 blocs arrivés par minute / 3 retranscrits = 2,7 vCPU, extrapolation linéaire.
    assert a2["vcpu_extrapoles"] == pytest.approx(2 * 4 / 3, rel=0.05)
    b = res["regle_b"]
    assert b["variante"] == "360p" and b["decide"] and b["marge_s"] == 1.0
    assert b["difference_2F_moins_1F"]["difference"] == pytest.approx(0.2, abs=0.02)
    assert b["verdict"] == "protégée"
    assert not res["regle_b_480p_rapporte"]["decide"]
    assert res["resumes"]["2F"]["envoi_s"].keys() == {"C1/360p", "C1/480p", "C6/360p",
                                                       "C6/480p"}
    assert res["memoire"]["recommandation"] is None
    assert "→ protégée" in ch.texte(res) and "→ instable" in ch.texte(res)


def test_video_degradee_en_2f(tmp_path: Path) -> None:
    for p in range(1, 4):
        essai(tmp_path, "1F", p, envoi_360p=0.3)
        essai(tmp_path, "2F", p, envoi_360p=3.0 + 0.1 * p)
    assert ch.analyser(tmp_path, TIRAGES)["regle_b"]["verdict"] == "dégradée"


@pytest.mark.parametrize(("bas", "haut", "attendu"), [
    (-0.5, 0.9, "protégée"), (1.2, 3.0, "dégradée"), (0.5, 1.5, "non concluant"),
    (math.nan, math.nan, "non concluant")])
def test_verdict_b(bas: float, haut: float, attendu: str) -> None:
    assert ch.verdict_b(st.Difference(0.0, bas, haut, 5), marge=1.0) == attendu


def test_essais_invalides(tmp_path: Path) -> None:
    essai(tmp_path, "1F", 1)
    essai(tmp_path, "2F", 1, retard_s=1.5)  # un départ 1,5 s après le calendrier
    essai(tmp_path, "2F", 2, invalide="VM du Cloud redémarrée")
    essai(tmp_path, "1F", 2, retard_s=0.9)  # sous 1 s : valide
    valides, invalides = ch.charger(tmp_path)
    assert sorted(e.nom[-5:] for e in valides) == ["1F_p1", "1F_p2"]
    raisons = {i["essai"][-5:]: i["raison"] for i in invalides}
    assert raisons.keys() == {"2F_p1", "2F_p2"}
    assert "1.500 s après le calendrier" in raisons["2F_p1"]
    assert raisons["2F_p2"] == "VM du Cloud redémarrée"


def test_ressources_et_arrets_memoire(tmp_path: Path) -> None:
    metriques = {
        "cpu_conteneur": serie({"node": "cloud", "name": "worker"}, lambda t: 1.8),
        "wss_conteneur": serie({"node": "cloud", "name": "worker"},
                               lambda t: 2e9 + (t - CHARGE[0])),
        "oom_conteneur": serie({"node": "cloud", "name": "worker"},
                               lambda t: 0.0 if t < CHARGE[0] + 600 else 1.0),
        "incertitude_horloge": serie({"node": "edge-a"}, lambda t: 0.004),
    }
    for p in (1, 2):
        essai(tmp_path, "1F", p)
        essai(tmp_path, "2F", p, metriques=metriques)
    res = ch.analyser(tmp_path, TIRAGES)
    ligne = next(x for x in res["essais"] if x["configuration"] == "2F")
    assert ligne["ressources"]["cpu_conteneur"]["cloud/worker"]["moyenne"] == pytest.approx(1.8)
    assert ligne["ressources"]["wss_conteneur"]["cloud/worker"]["max"] < 2e9 + 1200
    assert ligne["arrets_memoire"] == {"cloud/worker": 1.0}
    assert ligne["incertitude_horloge_s"] == pytest.approx(0.004)
    assert res["memoire"]["arrets_2F"] == ["cloud/worker"]
    assert "6 Go" in res["memoire"]["recommandation"]


def test_commande_et_campagne_separees(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    fabriquer(runs / "HY-P1_b1")
    essai(runs, "1F", 1)
    essai(runs, "2F", 1)
    # Les essais de charge n'entrent pas dans la campagne, et inversement.
    valides, _ = r.charger(runs)
    assert [e.nom for e in valides] == ["HY-P1_b1"]
    assert len(ch.charger(runs)[0]) == 2
    assert r.main(["charge", str(runs), "--tirages", "50"]) == 0
    sortie = json.loads((tmp_path / "analyse" / "charge.json").read_text())
    assert sortie["test"] == "charge" and sortie["valides"] == 2
    assert (tmp_path / "analyse" / "charge.txt").read_text().startswith("Test de charge")
    with pytest.raises(ValueError, match="essai de charge"):
        ch.lire(runs / "HY-P1_b1")

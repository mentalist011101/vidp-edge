"""Tests de S6-4 (spikes/s6-4-modeles-vad) : ordre des passages, contrôle des vidéos, calculs et
règle de décision, sur des résultats fabriqués. Ne lance ni Whisper ni ffmpeg."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

DOSSIER = Path(__file__).resolve().parents[2] / "spikes" / "s6-4-modeles-vad"


def _charger(nom: str):
    spec = importlib.util.spec_from_file_location(f"s6_4_{nom}", DOSSIER / f"{nom}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # requis par dataclass avant exécution
    spec.loader.exec_module(module)
    return module


analyser = _charger("analyser")
campagne = _charger("campagne")
transcrire = _charger("transcrire")

REFERENCES = {"C1": "un deux trois quatre cinq six sept huit neuf dix",
              "C6": "le chat dort sur le tapis rouge de la maison"}


def _resultat(texte: str, cpu_s: float, temps_s: float = 10.0) -> dict:
    """Chauffe + 2 blocs mesurés de 30 s + dernier bloc incomplet ; le texte est dans le 2e."""
    blocs = [{"duree_s": 30.0, "temps_s": 50.0, "cpu_s": 99.0, "texte": ""},
             {"duree_s": 30.0, "temps_s": temps_s, "cpu_s": cpu_s, "texte": texte},
             {"duree_s": 30.0, "temps_s": temps_s, "cpu_s": cpu_s, "texte": ""},
             {"duree_s": 12.0, "temps_s": 99.0, "cpu_s": 99.0, "texte": ""}]
    return {"blocs": blocs, "memoire_max_mo": 500.0}


def _texte(video: str, erreurs: int) -> str:
    """La référence avec `erreurs` mots remplacés (10 mots : 1 erreur = 10 points de WER)."""
    mots = REFERENCES[video].split()
    return " ".join(["x"] * erreurs + mots[erreurs:])


def _campagne(tmp: Path, erreurs: dict[str, dict[str, list[int]]], cpu: dict[str, float]) -> Path:
    for config in transcrire.CONFIGURATIONS:
        for video in ("C1", "C6"):
            for p, e in enumerate(erreurs.get(config, {}).get(video, [0] * 5), start=1):
                f = tmp / f"p{p}" / video / f"{config}.json"
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps(_resultat(_texte(video, e), cpu.get(config, 20.0))))
    return tmp


def test_ordre_tire_differe_d_un_passage_a_l_autre_et_reste_reproductible():
    ordres = [campagne.ordre(p) for p in range(1, 6)]
    assert all(sorted(o) == sorted(transcrire.CONFIGURATIONS) for o in ordres)
    assert len({tuple(o) for o in ordres}) == 5
    assert campagne.ordre(3) == campagne.ordre(3)


def test_configurations_conformes_a_d7():
    c = transcrire.CONFIGURATIONS
    assert c["small_vad"] == ("small", 1, True) and c["small_sans_vad"] == ("small", 1, False)
    assert c["turbo_vad"] == ("turbo", 5, True) and c["medium_vad"] == ("medium", 5, True)
    assert all(len(rev) == 40 for _, rev in transcrire.MODELES.values())  # révisions épinglées


def test_controle_des_videos_refuse_une_empreinte_differente(tmp_path: Path):
    faux = tmp_path / "cam1.mp4"
    faux.write_bytes(b"pas la bonne video")
    with pytest.raises(SystemExit, match="empreinte"):
        campagne.controler([faux])
    autre = tmp_path / "cam9.mp4"
    autre.write_bytes(b"")
    with pytest.raises(SystemExit, match="cam1.mp4 ou cam2.mp4"):
        campagne.controler([autre])


def test_grandeurs_d_un_passage():
    r = _resultat(_texte("C1", 2), cpu_s=15.0, temps_s=12.0)
    assert analyser.wer_passage(r, REFERENCES["C1"]) == pytest.approx(20.0)
    # Chauffe et dernier bloc incomplet exclus : 30 s de CPU pour 60 s d'audio.
    assert analyser.cpu_par_minute(r) == pytest.approx(30.0)
    assert analyser.temps_p95(r) == pytest.approx(12.0)


def test_bootstrap_degenere_quand_les_passages_sont_identiques():
    r = analyser.resumer([3.0] * 5)
    assert (r.bas, r.moyenne, r.haut) == (3.0, 3.0, 3.0)
    r = analyser.resumer([1.0, 2.0, 3.0, 4.0, 5.0])
    assert r.bas < 3.0 < r.haut and r.mediane == 3.0


def test_vad_garde_si_le_wer_ne_monte_pas(tmp_path: Path):
    d = _campagne(tmp_path, {}, {"small_vad": 10.0, "small_sans_vad": 14.0})
    a = analyser.analyser(d, references=REFERENCES)
    edge = a["vad"]["Edge (small, faisceau 1)"]
    assert edge["decision"].startswith("VAD gardé")
    assert edge["d_cpu_par_min"]["C1"]["moyenne"] == pytest.approx(-8.0)


def test_vad_retire_si_le_wer_monte_de_plus_de_2_points(tmp_path: Path):
    # Avec VAD : 1 mot faux sur 10 de plus à chaque passage (+10 points).
    d = _campagne(tmp_path, {"turbo_vad": {"C1": [1] * 5}}, {})
    a = analyser.analyser(d, references=REFERENCES)
    assert a["vad"]["Cloud (large-v3-turbo, faisceau 5)"]["decision"].startswith("VAD retiré")


def test_vad_non_concluant_si_l_intervalle_contient_la_tolerance(tmp_path: Path):
    d = _campagne(tmp_path, {"small_vad": {"C1": [0, 0, 0, 1, 1]}}, {})
    a = analyser.analyser(d, references=REFERENCES)
    assert a["vad"]["Edge (small, faisceau 1)"]["decision"].startswith("non concluant")


def test_taille_edge_small_garde_si_les_plus_legers_degradent(tmp_path: Path):
    d = _campagne(tmp_path, {"tiny_vad": {"C1": [3] * 5}, "base_vad": {"C1": [1] * 5}},
                  {"tiny_vad": 5.0, "base_vad": 10.0, "small_vad": 20.0})
    a = analyser.analyser(d, references=REFERENCES)
    assert a["taille_edge"]["decision"].startswith("small gardé")


def test_taille_edge_le_plus_leger_qui_passe_est_retenu(tmp_path: Path):
    d = _campagne(tmp_path, {}, {"tiny_vad": 5.0, "base_vad": 10.0, "small_vad": 20.0})
    a = analyser.analyser(d, references=REFERENCES)
    assert a["taille_edge"]["decision"].startswith("tiny_vad retenu")


def test_taille_edge_refuse_une_degradation_sur_c6(tmp_path: Path):
    d = _campagne(tmp_path, {"tiny_vad": {"C6": [2] * 5}},
                  {"tiny_vad": 5.0, "base_vad": 10.0, "small_vad": 20.0})
    a = analyser.analyser(d, references=REFERENCES)
    assert a["taille_edge"]["decision"].startswith("base_vad retenu")


def test_energie_et_rapport(tmp_path: Path):
    energie = _charger_energie()
    machine = energie.Machine(nom="codespace", role="edge", vcpu=4, memoire_go=16,
                              ccf_architecture="moyenne", fils_cpu_physique=4,
                              boavizta={"a": 142.374, "b": 0.0634858, "c": 20.4511,
                                        "d": -3.78271})
    d = _campagne(tmp_path, {}, {"small_vad": 10.0, "small_sans_vad": 14.0})
    a = analyser.analyser(d, machine=machine, references=REFERENCES)
    vad = a["vad"]["Edge (small, faisceau 1)"]
    assert vad["d_energie_ccf_j_par_min"]["C1"]["moyenne"] < 0  # moins de CPU, moins d'énergie
    texte = analyser.markdown(a)
    assert "VAD, Edge" in texte and "Taille du modèle de l'Edge" in texte


def _charger_energie():
    chemin = DOSSIER.parents[1] / "observability" / "energie" / "energie.py"
    spec = importlib.util.spec_from_file_location("energie", chemin)
    module = importlib.util.module_from_spec(spec)
    sys.modules["energie"] = module
    spec.loader.exec_module(module)
    return module

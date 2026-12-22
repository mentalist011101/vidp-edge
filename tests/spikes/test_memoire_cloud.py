"""Tests de analyse.py (S3-0) : règle du débat #58 appliquée sans ajustement, sur des données
fabriquées. N'utilise que la bibliothèque standard et ne lance ni Docker ni k3d.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "spikes" / "s3-0-memoire-cloud" / "analyse.py"
spec = importlib.util.spec_from_file_location("analyse_memoire", SCRIPT)
analyse = importlib.util.module_from_spec(spec)
sys.modules["analyse_memoire"] = analyse  # requis par dataclass avant exécution
spec.loader.exec_module(analyse)

GIO = 2**30


def ts(s: int) -> str:
    return f"2026-12-22T10:{s // 60:02d}:{s % 60:02d}.000Z"


def passage(dossier: Path, ws_gio: list[float], *, oom: int = 0, pods: list | None = None,
            blocs: int = 12, etat: str = "complete", ws_avant_gio: float = 0.0) -> Path:
    """Passage fabriqué : un échantillon par seconde à partir de t = 10 s ; phases à 10, 20, 30
    et à la fin. Un échantillon pris avant le déploiement (t = 5 s) vaut ws_avant_gio."""
    dossier.mkdir(parents=True)
    (dossier / "passage.json").write_text(json.dumps({"etat_retranscription": etat,
                                                     "cpu_hote": "test"}))
    fin = 10 + len(ws_gio)
    with (dossier / "phases.csv").open("w") as f:
        f.write(f"ts,phase\n{ts(0)},creation\n{ts(10)},deploiement\n{ts(20)},repos\n"
                f"{ts(30)},retranscription\n{ts(fin)},fin_{etat}\n")
    with (dossier / "echantillons.csv").open("w", newline="") as f:
        e = csv.writer(f)
        e.writerow(["ts", "current", "anon", "file", "inactive_file", "working_set", "peak",
                    "oom_kill"])
        e.writerow([ts(5), 0, 0, 0, 0, int(ws_avant_gio * GIO), "", 0])
        for i, valeur in enumerate(ws_gio):
            octets = int(valeur * GIO)
            dernier = i == len(ws_gio) - 1
            e.writerow([ts(10 + i), octets + 100, octets // 2, 0, 100, octets, "",
                        oom if dernier else 0])
    (dossier / "pods.json").write_text(json.dumps({"items": pods or []}))
    journal = [json.dumps({"etape": "bloc", "calcul_s": 20.0, "rss_max_mo": 2300})
               for _ in range(blocs)]
    (dossier / "retranscription.log").write_text("\n".join(journal) + "\n")
    return dossier


def pod(espace: str, nom: str, *, redemarrages: int = 0, raison: str | None = None,
        evince: bool = False) -> dict:
    statut: dict = {"containerStatuses": [{"restartCount": redemarrages, "state": {},
                                           "lastState": {}}]}
    if raison:
        statut["containerStatuses"][0]["lastState"] = {"terminated": {"reason": raison}}
    if evince:
        statut["reason"] = "Evicted"
    return {"metadata": {"namespace": espace, "name": nom}, "status": statut}


def test_passage_sous_le_seuil_passe(tmp_path: Path) -> None:
    p = analyse.analyser_passage(passage(tmp_path / "p", [1.0] * 20 + [3.6] * 5), 1)
    assert p.ws_max_gio == 3.6 and p.passe and not p.tue
    assert p.ws_max_repos_gio == 1.0 and p.ws_max_retranscription_gio == 3.6


def test_seuil_depasse_echoue(tmp_path: Path) -> None:
    p = analyse.analyser_passage(passage(tmp_path / "p", [1.0] * 20 + [3.61]), 1)
    assert not p.passe and not p.tue


def test_echantillon_avant_le_deploiement_ignore(tmp_path: Path) -> None:
    p = analyse.analyser_passage(passage(tmp_path / "p", [1.0] * 25, ws_avant_gio=3.9), 1)
    assert p.ws_max_gio == 1.0 and p.passe


def test_oom_kill_compte_comme_processus_tue(tmp_path: Path) -> None:
    p = analyse.analyser_passage(passage(tmp_path / "p", [1.0] * 25, oom=1), 1)
    assert p.tue and not p.passe


def test_retranscription_incomplete_compte_comme_tuee(tmp_path: Path) -> None:
    p = analyse.analyser_passage(passage(tmp_path / "p", [1.0] * 25, blocs=11), 1)
    assert p.tue and not p.passe
    p = analyse.analyser_passage(passage(tmp_path / "q", [1.0] * 25, etat="echec"), 2)
    assert p.tue and not p.passe


def test_pods_tues_hors_redemarrages_du_demarrage_de_k3s() -> None:
    pods = {"items": [
        pod("kube-system", "helm-install-traefik-crd-x", redemarrages=2),
        pod("vidp", "cloud-1", redemarrages=1),
        pod("kube-system", "coredns-1", raison="OOMKilled"),
        pod("vidp", "nginx-1", evince=True),
    ]}
    assert analyse.pods_tues(pods) == ["vidp/cloud-1 : 1 redémarrage(s)",
                                       "kube-system/coredns-1 : OOMKilled",
                                       "vidp/nginx-1 : évincé"]


def test_verdict_a_seulement_si_les_5_passages_passent(tmp_path: Path) -> None:
    bons = [analyse.analyser_passage(passage(tmp_path / f"p{i}", [2.0] * 25), i)
            for i in range(1, 6)]
    assert analyse.verdict(bons) == "A"
    assert analyse.verdict(bons[:4]) == "incomplet"
    mauvais = analyse.analyser_passage(passage(tmp_path / "x", [3.7] * 25), 5)
    assert analyse.verdict([*bons[:4], mauvais]) == "D"


def test_donnees_manquantes_ne_passent_pas(tmp_path: Path) -> None:
    (tmp_path / "vide").mkdir()
    p = analyse.analyser_passage(tmp_path / "vide", 1)
    assert p.tue and not p.passe and p.erreurs

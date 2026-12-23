"""Vérification des séries `up` reçues par le Prometheus de l'observation (S5-4 c)."""

import importlib.util
from pathlib import Path

CHEMIN = Path(__file__).resolve().parents[1] / "deploy" / "ansible" / "verifier_metriques.py"
spec = importlib.util.spec_from_file_location("verifier_metriques", CHEMIN)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

REPONSE = {"status": "success", "data": {"resultType": "vector", "result": [
    {"metric": {"__name__": "up", "node": "edge-a", "job": "edge"}, "value": [0, "1"]},
    {"metric": {"__name__": "up", "node": "cloud", "job": "cloud-worker"}, "value": [0, "1"]},
]}}


def test_tous_presents() -> None:
    assert module.manquants(REPONSE, ["edge-a:edge", "cloud:cloud-worker"]) == []


def test_job_ou_noeud_manquant() -> None:
    assert module.manquants(REPONSE, ["edge-a:ebpf", "cloud:edge", "edge-a:edge"]) == [
        "edge-a:ebpf", "cloud:edge"]


def test_reponse_vide() -> None:
    assert module.manquants({}, ["edge-a:edge"]) == ["edge-a:edge"]


def test_etiquette_service_pour_loki() -> None:
    loki = {"data": {"result": [{"metric": {"node": "cloud", "service": "cloud-worker"},
                                 "value": [0, "12"]}]}}
    assert module.manquants(loki, ["cloud:cloud-worker"], "service") == []
    assert module.manquants(loki, ["cloud:cloud-worker"]) == ["cloud:cloud-worker"]


def test_option_etiquette(capsys, monkeypatch) -> None:
    import io
    import json
    loki = {"data": {"result": [{"metric": {"node": "edge-a", "service": "edge"}}]}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(loki)))
    assert module.main(["--etiquette", "service", "edge-a:edge"]) == 0

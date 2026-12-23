"""Épinglage des VM selon lscpu (T3, deploy/terraform/epinglage.py)."""

import importlib.util
import json
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "epinglage", RACINE / "deploy" / "terraform" / "epinglage.py")
epinglage = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = epinglage
_spec.loader.exec_module(epinglage)

# Codespace de 4 cœurs attendu : 2 cœurs physiques à 2 fils, fils frères 0/2 et 1/3.
DEUX_COEURS = """# The following is the parsable format
# CPU,Core,Socket
0,0,0
1,1,0
2,0,0
3,1,0
"""
QUATRE_COEURS = "0,0,0\n1,1,0\n2,2,0\n3,3,0\n"


def test_deux_coeurs_de_deux_fils() -> None:
    r = epinglage.epingler(DEUX_COEURS)
    assert r["epinglage"] == {"edge-a": "0,2", "cloud": "1,3"}
    assert r["raison"] is None
    assert [c["fils"] for c in r["topologie"]] == [[0, 2], [1, 3]]


def test_autre_topologie_pas_d_epinglage() -> None:
    r = epinglage.epingler(QUATRE_COEURS)
    assert r["epinglage"] == {}
    assert "4 cœur(s)" in r["raison"]


def test_fichier_terraform(tmp_path, monkeypatch, capsys) -> None:
    import io
    sortie = tmp_path / "epinglage.auto.tfvars.json"
    monkeypatch.setattr("sys.stdin", io.StringIO(DEUX_COEURS))
    assert epinglage.main(["--sortie", str(sortie)]) == 0
    assert json.loads(sortie.read_text()) == {"epinglage": {"edge-a": "0,2", "cloud": "1,3"}}
    assert json.loads(capsys.readouterr().out)["raison"] is None

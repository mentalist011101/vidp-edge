"""Énergie selon SCI avec Cloud Carbon Footprint et Boavizta (S4-4, D8).

Tests fonctionnels du calcul : aucune énergie n'est mesurée ici. Les valeurs de référence de
Boavizta ont été produites par leur paquet (boaviztapi 3.0.0) :
CPUConsumptionProfileModel().compute_consumption_profile_model(cpu_tdp=150), puis
apply_consumption_profile(x).
"""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "energie", RACINE / "observability" / "energie" / "energie.py")
energie = importlib.util.module_from_spec(_spec)
sys.modules["energie"] = energie  # dataclasses résout ses annotations par le module
_spec.loader.exec_module(energie)

# Boavizta, TDP de 150 W : paramètres et puissances (W) rendus par boaviztapi 3.0.0.
TDP150 = {"a": 76.271901, "b": 0.064171, "c": 20.451103, "d": -2.845547}
TDP150_W = {0: 17.888, 10: 48.2507, 25: 78.7988, 50: 112.2274, 75: 135.3908, 100: 153.1339}


def machine(nom: str = "edge-a", role: str = "edge", vcpu: int = 2, memoire_go: float = 4,
            architecture: str = "Cascade Lake", boavizta: dict | None = None,
            fils: int = 40) -> energie.Machine:
    return energie.Machine(nom=nom, role=role, vcpu=vcpu, memoire_go=memoire_go,
                           ccf_architecture=architecture, boavizta=boavizta or TDP150,
                           fils_cpu_physique=fils)


def test_ccf_lineaire_par_vcpu_plus_memoire() -> None:
    m = machine()
    # Cascade Lake : 0,69 à 4,06 W par vCPU ; 0,392 W par Go.
    assert energie.puissance_ccf(m, 0) == pytest.approx(2 * 0.69 + 4 * 0.392)
    assert energie.puissance_ccf(m, 1) == pytest.approx(2 * 4.06 + 4 * 0.392)
    assert energie.puissance_ccf(m, 0.5) == pytest.approx(2 * (0.69 + 0.5 * 3.37) + 1.568)
    inconnu = machine(architecture="moyenne")
    assert energie.puissance_ccf(inconnu, 1) == pytest.approx(2 * 3.5 + 1.568)


@pytest.mark.parametrize(("charge", "attendu"), sorted(TDP150_W.items()))
def test_boavizta_reproduit_le_paquet_de_reference(charge: int, attendu: float) -> None:
    # VM qui aurait tout le processeur et pas de mémoire : la puissance du processeur seul.
    m = machine(vcpu=40, memoire_go=0, fils=40)
    assert energie.puissance_boavizta(m, charge / 100) == pytest.approx(attendu, rel=1e-4)


def test_boavizta_part_de_la_vm_et_memoire() -> None:
    m = machine(vcpu=2, memoire_go=32, fils=40)
    ram_repos = (3.0 + 0.055 * 32) * 0.7
    assert energie.puissance_boavizta(m, 0) == pytest.approx(TDP150_W[0] * 2 / 40 + ram_repos,
                                                            rel=1e-4)
    ram_pleine = 3.0 + 0.055 * 32
    assert energie.puissance_boavizta(m, 1) == pytest.approx(TDP150_W[100] * 2 / 40 + ram_pleine,
                                                            rel=1e-4)


def test_boavizta_jamais_negatif() -> None:
    m = machine(boavizta={"a": 1.0, "b": 0.01, "c": 1.0, "d": -50.0}, memoire_go=0)
    assert energie.puissance_boavizta(m, 0) == 0


@pytest.mark.parametrize("erreur", [
    {"role": "client"}, {"architecture": "Pentium"}, {"boavizta": {"a": 1}}, {"vcpu": 64},
])
def test_machine_mal_decrite_refusee(erreur: dict) -> None:
    with pytest.raises(ValueError):
        machine(**erreur)


def test_repartition_par_conteneur_et_pas_manquants() -> None:
    m = machine(vcpu=2)
    noeud = {
        "utilisation": [0.5, 0.5, None, 0.0],
        # Pas 0 : 1 cœur utilisé, partagé entre edge (0,75) et cloud (0,25).
        # Pas 1 : cAdvisor compte 1,5 cœur alors que la machine en utilise 1 : on normalise.
        "conteneurs": {"edge": [0.75, 1.0, 0.0, 0.0], "cloud": [0.25, 0.5, 0.0, 0.0]},
    }
    e = energie.energie_machine(m, noeud, 15, "ccf")
    p_moitie, p_repos = energie.puissance_ccf(m, 0.5), energie.puissance_ccf(m, 0.0)
    assert e["wh"] == pytest.approx((2 * p_moitie + p_repos) * 15 / 3600)
    assert e["conteneurs_wh"]["edge"] == pytest.approx(p_moitie * 15 * (0.75 + 1 / 1.5) / 3600)
    assert e["conteneurs_wh"]["cloud"] == pytest.approx(p_moitie * 15 * (0.25 + 0.5 / 1.5) / 3600)
    # Le repos (pas 3) n'est attribué à aucun conteneur ; rien n'est perdu ni compté deux fois.
    assert e["hors_conteneurs_wh"] == pytest.approx(p_repos * 15 / 3600)
    assert sum(e["conteneurs_wh"].values()) + e["hors_conteneurs_wh"] == pytest.approx(e["wh"])
    assert (e["pas_mesures"], e["pas_manquants"]) == (3, 1)


def series(noeuds: dict) -> dict:
    return {"debut": 0, "fin": 45, "pas_s": 15, "t": [0, 15, 30, 45], "noeuds": noeuds}


def test_energie_par_resultat_observation_exclue() -> None:
    machines = {n: machine(nom=n, role=r) for n, r in
                [("edge-a", "edge"), ("cloud", "cloud"), ("observation", "observation")]}
    s = series({n: {"utilisation": [0.25] * 4, "conteneurs": {}} for n in machines})
    r = energie.calculer(machines, s, resultats=10, pue=1.2, intensite_g_par_kwh=500)
    for modele, puissance in (("ccf", energie.puissance_ccf),
                              ("boavizta", energie.puissance_boavizta)):
        par_machine = puissance(machines["edge-a"], 0.25) * 60 / 3600 * 1.2
        res = r["modeles"][modele]
        assert res["perimetre_wh"] == pytest.approx(2 * par_machine)
        assert res["observation_wh"] == pytest.approx(par_machine)
        assert res["wh_par_resultat"] == pytest.approx(2 * par_machine / 10)
        assert res["sci_g_co2_par_resultat"] == pytest.approx(2 * par_machine / 1000 * 500 / 10)
    assert r["ecart_boavizta_sur_ccf"] == pytest.approx(
        r["modeles"]["boavizta"]["perimetre_wh"] / r["modeles"]["ccf"]["perimetre_wh"])
    assert "f584c549" in r["sources"]["ccf"] and "3.0.0" in r["sources"]["boavizta"]


def test_machine_non_decrite_et_machine_sans_donnees() -> None:
    with pytest.raises(ValueError, match="edge-b"):
        energie.calculer({"edge-a": machine()}, series(
            {"edge-a": {"utilisation": [0] * 4}, "edge-b": {"utilisation": [0] * 4}}), 1)
    r = energie.calculer({"edge-a": machine(), "cloud": machine(nom="cloud", role="cloud")},
                         series({"edge-a": {"utilisation": [0] * 4}}), 0)
    assert r["machines_sans_donnees"] == ["cloud"]
    assert r["modeles"]["ccf"]["wh_par_resultat"] is None  # pas de résultat utile : pas de E/R


def test_fichier_exemple_des_machines_valide() -> None:
    machines = energie.lire_machines(RACINE / "observability" / "energie" /
                                     "machines.exemple.toml")
    assert sorted(machines) == ["cloud", "edge-a", "edge-b", "observation"]
    assert machines["observation"].role == "observation"


class FauxPrometheus(BaseHTTPRequestHandler):
    """query_range : utilisation de edge-a, et cœurs d'un conteneur avec un trou et un NaN."""

    requetes: list[str] = []

    def do_GET(self) -> None:  # noqa: N802
        q = parse_qs(urlparse(self.path).query)
        FauxPrometheus.requetes.append(q["query"][0])
        debut = float(q["start"][0])
        if "node_cpu_seconds_total" in q["query"][0]:
            result = [{"metric": {"node": "edge-a"},
                       "values": [[debut + 15 * i, "0.5"] for i in range(5)]}]
        else:
            result = [{"metric": {"node": "edge-a", "name": "vidp-edge-a-1"},
                       "values": [[debut, "0.4"], [debut + 30, "NaN"], [debut + 45, "0.6"]]}]
        corps = json.dumps({"status": "success",
                            "data": {"resultType": "matrix", "result": result}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(corps)

    def log_message(self, *args: object) -> None:
        pass


def test_collecter_puis_calculer_en_ligne_de_commande(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    serveur = HTTPServer(("127.0.0.1", 0), FauxPrometheus)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{serveur.server_port}"
        cpu = tmp_path / "cpu.json"
        assert energie.main(["collecter", "--prometheus", url, "--debut",
                             "2026-12-23T08:00:00Z", "--fin", "2026-12-23T08:01:00Z",
                             "-o", str(cpu)]) == 0
    finally:
        serveur.shutdown()
    s = json.loads(cpu.read_text())
    assert len(s["t"]) == 5 and s["noeuds"]["edge-a"]["utilisation"] == [0.5] * 5
    assert s["noeuds"]["edge-a"]["conteneurs"]["vidp-edge-a-1"] == [0.4, None, None, 0.6, None]
    assert any("node_cpu_seconds_total" in r for r in FauxPrometheus.requetes)

    machines = tmp_path / "machines.toml"
    machines.write_text('[machines.edge-a]\nrole = "edge"\nvcpu = 2\nmemoire_go = 4\n'
                        'ccf_architecture = "moyenne"\nfils_cpu_physique = 40\n'
                        'boavizta = { a = 76.271901, b = 0.064171, c = 20.451103, '
                        'd = -2.845547 }\n')
    rapport = tmp_path / "rapport.json"
    assert energie.main(["calculer", "--machines", str(machines), "--cpu", str(cpu),
                         "--resultats", "4", "-o", str(rapport)]) == 0
    r = json.loads(rapport.read_text())
    m = energie.lire_machines(machines)["edge-a"]
    attendu = energie.puissance_ccf(m, 0.5) * 5 * 15 / 3600
    assert r["modeles"]["ccf"]["perimetre_wh"] == pytest.approx(attendu)
    assert r["modeles"]["ccf"]["wh_par_resultat"] == pytest.approx(attendu / 4)
    assert "par résultat" in capsys.readouterr().out

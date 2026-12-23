"""Exporteur eBPF du réseau (S4-2 b) : lecture de bpftrace, noms de nœuds, métriques.

Le chargement des programmes dans le noyau n'est pas testé ici (droits root) : voir
observability/README.md pour la vérification faite sur une paire veth.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

CHEMIN = Path(__file__).resolve().parents[1] / "observability" / "ebpf" / "exporteur.py"
_spec = importlib.util.spec_from_file_location("exporteur_ebpf", CHEMIN)
assert _spec and _spec.loader
ebpf = importlib.util.module_from_spec(_spec)
sys.modules["exporteur_ebpf"] = ebpf
_spec.loader.exec_module(ebpf)


def ligne(table: str, valeurs: dict[str, int]) -> str:
    return json.dumps({"type": "map", "data": {table: valeurs}})


def releve() -> ebpf.Releve:
    r = ebpf.Releve()
    for texte in [
        json.dumps({"type": "attached_probes", "data": {"probes": 5}}),
        "",  # table vide : bpftrace écrit une ligne vide
        ligne("@octets", {"eth0,10.0.0.2,10.0.0.5": 1000, "eth0,10.0.0.2,10.0.0.9": 300,
                          "eth0,10.0.0.2,8.8.8.8": 20, "veth1,10.0.0.2,10.0.0.5": 999}),
        ligne("@retransmissions", {"10.0.0.2,10.0.0.5": 3}),
        json.dumps({"type": "map", "data": {"@srtt_us": {"10.0.0.2,10.0.0.5": 40000,
                                                          "10.0.0.2,10.0.0.6": 20000}}}),
    ]:
        r.lire(texte)
    return r


NOMS = {"10.0.0.2": "edge-a", "10.0.0.5": "cloud", "10.0.0.6": "cloud",
        "10.0.0.9": "observation"}


def test_lecture_de_la_sortie_json_de_bpftrace() -> None:
    r = releve()
    assert r.octets[("eth0", "10.0.0.2", "10.0.0.5")] == 1000
    assert r.retransmissions == {("10.0.0.2", "10.0.0.5"): 3}
    r.lire(ligne("@octets", {"eth0,10.0.0.2,10.0.0.5": 1500}))  # valeurs cumulées
    assert r.octets == {("eth0", "10.0.0.2", "10.0.0.5"): 1500}


def test_octets_par_noeud_sur_les_interfaces_choisies() -> None:
    valeurs = ebpf.agreger(releve(), {"eth0"}, NOMS)
    assert valeurs["octets"] == {
        ("eth0", "edge-a", "cloud"): 1000,  # WAN
        ("eth0", "edge-a", "observation"): 300,  # supervision, à part
        ("eth0", "edge-a", "autre"): 20,
    }  # veth1 ignorée : le même paquet n'est pas compté deux fois
    assert valeurs["retransmissions"] == {("edge-a", "cloud"): 3}
    assert valeurs["srtt_s"] == {("edge-a", "cloud"): pytest.approx(0.03)}


def test_noeuds_par_adresse_ou_par_nom() -> None:
    assert ebpf.lire_noeuds(" cloud, edge-a=10.0.0.2 ,") == [("cloud", None),
                                                             ("edge-a", "10.0.0.2")]
    noms = ebpf.resoudre([("localhost", None), ("cloud", "10.0.0.5"),
                          ("inconnu.invalid", None)])
    assert noms["10.0.0.5"] == "cloud" and noms.get("127.0.0.1") == "localhost"
    assert "inconnu.invalid" not in noms.values()


def test_metriques_prometheus() -> None:
    from prometheus_client import CollectorRegistry, generate_latest

    registre = CollectorRegistry()
    registre.register(ebpf.Collecteur(releve(), {"eth0"},
                                      [(nom, ip) for ip, nom in NOMS.items()]))
    texte = generate_latest(registre).decode()
    assert ('vidp_reseau_octets_envoyes_total{destination="cloud",interface="eth0",'
            'source="edge-a"} 1000.0') in texte
    assert 'vidp_reseau_retransmissions_total{destination="cloud",source="edge-a"} 3.0' in texte
    assert 'vidp_reseau_srtt_secondes{destination="cloud",source="edge-a"} 0.03' in texte


def test_le_script_bpftrace_n_utilise_que_des_tracepoints() -> None:
    script = CHEMIN.with_name("reseau.bt").read_text()
    sondes = [ligne for ligne in script.splitlines() if ligne and ligne[0].isalpha()]
    assert all(s.startswith(("tracepoint:", "interval:")) for s in sondes), sondes
    for sonde in ("net:net_dev_start_xmit", "tcp:tcp_retransmit_skb", "tcp:tcp_probe"):
        assert f"tracepoint:{sonde}" in script


def test_tcp_probe_sans_skaddr() -> None:
    """#201 : skaddr n'existe pas dans le noyau 6.8 d'Ubuntu 24.04 ; saddr/daddr partout."""
    script = CHEMIN.with_name("reseau.bt").read_text()
    code = "\n".join(ligne for ligne in script.splitlines() if not ligne.lstrip().startswith("//"))
    assert "skaddr" not in code
    assert "args->saddr[4]" in code and "args->daddr[7]" in code

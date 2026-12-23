"""Commandes des perturbations (experiments/essai/perturbations.py, protocole point 3)."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from experiments.essai import perturbations as p


def test_coupure_dans_les_deux_sens_et_pour_les_pods() -> None:
    script = p.nft_coupure("ens3")
    assert 'iifname "ens3" reject' in script and 'oifname "ens3" reject' in script
    assert "hook forward" in script and "lo" not in script
    c = p.commandes("P1", "ens3")
    assert c.retirer == "nft delete table inet vidp_essai" and "nft -f -" in c.appliquer


def test_coupure_restreinte_a_une_cible_en_dev() -> None:
    script = p.nft_coupure("eth0", "172.18.0.4")
    assert 'iifname "eth0" ip saddr 172.18.0.4 reject' in script
    assert 'oifname "eth0" ip daddr 172.18.0.4 reject' in script


@pytest.mark.skipif(shutil.which("nft") is None, reason="nft absent")
def test_script_nft_valide() -> None:
    # -c : vérification seulement, rien n'est appliqué au réseau.
    r = subprocess.run([shutil.which("nft"), "-c", "-f", "-"],  # noqa: S603
                       input=p.nft_coupure("eth0"), text=True, capture_output=True, check=False)
    if "Operation not permitted" in r.stderr:
        pytest.skip("nft -c demande des droits ici")
    assert r.returncode == 0, r.stderr


def test_debit_et_charge() -> None:
    assert p.commandes("P2", "ens3").appliquer == "tc qdisc replace dev ens3 root netem rate 10mbit"
    assert p.commandes("P3", "ens3").retirer == "tc qdisc del dev ens3 root"
    c = p.commandes("P4", "ens3", duree_s=60)
    assert c.retirer is None and c.appliquer.endswith("--cpu 1 --timeout 60s")
    assert "@sha256:" in c.appliquer


def test_planifier() -> None:
    s = p.planifier("tc qdisc del dev ens3 root", 120)
    assert s.startswith("systemd-run --unit=vidp-essai-retrait --on-active=120.000s")
    d = p.planifier("nft delete table inet vidp_essai", 2.5, avec_systemd=False)
    assert "sleep 2.500; nft delete table inet vidp_essai" in d and d.endswith("&")

"""Banc de faux WAN (tests/outils_reseau.py) : il coupe, rétablit et bride comme prévu.

Vérifie le banc avant de s'en servir pour les tests de panne de S2-4. Ignoré sans root ni
iproute2 et nftables. Aucune mesure de performance : seulement des constats fonctionnels.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from edge.buffer import Buffer
from tests.outils_envoi import deposer_tout
from tests.outils_reseau import FauxWan, attendre, disponible, faux_wan

raison = disponible()
pytestmark = pytest.mark.skipif(raison is not None, reason=raison or "")

@pytest.fixture
def wan() -> Iterator[FauxWan]:
    with faux_wan() as w:
        w.lancer_cloud("--panne-tous-les", "0")
        yield w


def test_coupure_puis_retablissement(wan: FauxWan) -> None:
    assert wan.joindre("edge") is not None
    for sens in ("aller", "retour", "deux"):
        wan.couper(sens)
        assert wan.joindre("edge") is None, f"coupure « {sens} » sans effet"
        assert wan.joindre("cloud") is not None  # le Cloud lui-même tourne toujours
        wan.retablir()
        attendre(lambda: wan.joindre("edge") is not None, 10, f"pas de retour après « {sens} »")


def test_bridage_configure(wan: FauxWan) -> None:
    wan.brider(5000)
    sortie = subprocess.run(  # noqa: S603
        ["ip", "netns", "exec", wan.ns_edge, "tc", "qdisc", "show", "dev",  # noqa: S607
         wan.carte_edge], capture_output=True, text=True, check=True).stdout
    assert "tbf" in sortie and "5Mbit" in sortie
    assert wan.joindre("edge") is not None
    wan.brider(0)


_ENVOYEUR = r"""
import signal, sys, threading
from pathlib import Path
from edge.envoyeur import ConfigEnvoyeur, Envoyeur
arret = threading.Event()
signal.signal(signal.SIGTERM, lambda *a: arret.set())
Envoyeur(ConfigEnvoyeur(Path(sys.argv[1]), sys.argv[2], delai_requete_s=1, lien_plafond_s=1,
                        essai_base_s=0.5, scrutation_s=0.1)).executer(arret)
"""


def test_envoyeur_a_travers_un_wan_coupe(wan: FauxWan, tmp_path: Path) -> None:
    """Premier usage du banc : coupure de quelques secondes, puis tout arrive une fois."""
    tous = deposer_tout(tmp_path, segments=3, blocs=2)
    wan.couper("deux")
    envoyeur = wan.python("edge", "-c", _ENVOYEUR, str(tmp_path),
                          wan.url_cloud)
    try:
        time.sleep(3)  # coupure en cours : rien ne doit arriver
        assert wan.joindre("cloud")["journal"] == []
        assert len(list((tmp_path / "a-envoyer").glob("*.json"))) == len(tous)
        wan.retablir()
        attendre(lambda: not list((tmp_path / "a-envoyer").glob("*.json")), 30,
                 "file pas vidée après le rétablissement")
    finally:
        envoyeur.terminate()
        envoyeur.wait(timeout=10)
    etat = wan.joindre("cloud")
    chemins = [p for p, _ in etat["journal"]]
    assert len(etat["recus"]) == len(tous)
    assert len(chemins) == len(set(chemins)), "un élément envoyé deux fois"
    b = Buffer(tmp_path)
    assert all(v == 0 for v in b.pertes().values())
    assert b.etats() == {"confirme": len(tous)}

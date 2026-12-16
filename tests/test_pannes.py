"""Tests de panne de S2-4 (D4, D10) à travers le faux WAN : critère, pertes = 0.

- coupure du WAN de 2 min pendant une production continue ;
- confirmation perdue : le Cloud enregistre l'élément, sa réponse ne revient pas ;
- coupure pendant une écriture : côté Cloud (lien coupé au milieu du corps d'un segment) et côté
  Edge (processus tué par kill -9 pendant qu'il produit et envoie, lien coupé).

« Pertes = 0 » se vérifie de bout en bout : chaque clé produite est reçue par le Cloud, une seule
fois créée (un seul 201 ; les rejeux reçoivent 200 « déjà reçu »), avec la bonne empreinte, et
les compteurs de pertes du buffer restent à 0. Ignoré sans root, iproute2 et nftables (donc en
CI). Durée de la coupure longue : VIDP_COUPURE_S, 120 s par défaut (énoncé de S2-4).

Aucune mesure de performance ici : seulement des constats (reçu ou non, combien de fois).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from common.ids import EventId
from edge.buffer import Buffer
from tests.edge_simule import attendus
from tests.outils_envoi import NODE, VIDEO, deposer
from tests.outils_reseau import FauxWan, attendre, disponible, faux_wan

raison = disponible()
pytestmark = pytest.mark.skipif(raison is not None, reason=raison or "")

COUPURE_S = float(os.environ.get("VIDP_COUPURE_S", "120"))


@pytest.fixture
def wan() -> Iterator[FauxWan]:
    with faux_wan() as w:
        yield w


def lancer_edge(wan: FauxWan, racine: Path, *options: str) -> subprocess.Popen:
    return wan.python("edge", "-m", "tests.edge_simule", str(racine), wan.url_cloud, *options,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def arreter(p: subprocess.Popen, sig: int = signal.SIGTERM) -> None:
    p.send_signal(sig)
    p.wait(timeout=20)


def cle_du_chemin(chemin: str) -> str:
    """/api/v1/segments/edge-a/<video>/360p/3 → edge-a/<video>/3/360p (clé d'envoi)."""
    parties = chemin.split("/")
    node, video = parties[4], parties[5]
    if parties[3] == "videos":
        return EventId(node, video, None, None).key()
    if parties[3] == "sous-titres":
        return EventId(node, video, int(parties[6]), "st").key()
    return EventId(node, video, int(parties[7]), parties[6]).key()


def confirmes(racine: Path) -> int:
    return len(list((racine / "envoye").glob("*.json")))


def verifier_zero_perte(wan: FauxWan, racine: Path, cles: list[str]) -> dict:
    """Chaque clé reçue une seule fois créée, intacte ; buffer sans perte ni reste."""
    etat = wan.etat_cloud()
    crees = Counter(cle_du_chemin(p) for p, code in etat["journal"] if code == 201)
    assert sorted(crees) == sorted(cles), "clé jamais reçue, ou reçue sans avoir été produite"
    assert max(crees.values()) == 1, f"créé deux fois : {[c for c, n in crees.items() if n > 1]}"
    recus = {cle_du_chemin(p): sha for p, sha in etat["recus"].items()}
    b = Buffer(racine)
    try:
        for cle in cles:
            assert recus[cle] == b.ligne(cle.replace("/", "__") + ".json")["sha256"], cle
        assert all(n == 0 for n in b.pertes().values()), b.pertes()
        assert b.etats() == {"confirme": len(cles)}
    finally:
        b.fermer()
    assert not list((racine / "a-envoyer").iterdir()), "reste dans a-envoyer/"
    return etat


def test_coupure_wan_de_2_min(wan: FauxWan, tmp_path: Path) -> None:
    """Production continue (1 segment par seconde) ; WAN coupé dans les deux sens."""
    wan.lancer_cloud("--panne-tous-les", "0")
    segments = int(COUPURE_S) + 30
    cles = attendus(segments)
    edge = lancer_edge(wan, tmp_path, "--segments", str(segments), "--periode-s", "1")
    try:
        attendre(lambda: confirmes(tmp_path) >= 5, 30, "rien de confirmé avant la coupure")
        wan.couper("deux")
        avant = len(wan.etat_cloud()["journal"])
        produits_avant = len(list((tmp_path / "a-envoyer").glob("*.json")))
        time.sleep(COUPURE_S)
        etat = wan.etat_cloud()
        assert len(etat["journal"]) <= avant + 2, "le Cloud a reçu pendant la coupure"
        assert len(list((tmp_path / "a-envoyer").glob("*.json"))) > produits_avant, \
            "la production s'est arrêtée pendant la coupure"
        wan.retablir()
        attendre(lambda: confirmes(tmp_path) == len(cles), 120,
                 "file pas vidée après le rétablissement")
    finally:
        arreter(edge)
    verifier_zero_perte(wan, tmp_path, cles)


def test_confirmation_perdue_a_travers_le_wan(wan: FauxWan, tmp_path: Path) -> None:
    """Le Cloud traite la requête, puis le retour est coupé : la réponse ne revient jamais."""
    wan.lancer_cloud("--panne-tous-les", "0", "--latence-s", "3")
    cles = attendus(4)
    edge = lancer_edge(wan, tmp_path, "--segments", "4", "--periode-s", "0",
                       "--delai-requete-s", "5")
    try:
        attendre(lambda: wan.etat_cloud()["en_cours"] > 0, 30, "aucune requête en cours",
                 pas_s=0.05)
        wan.couper("retour")
        avant = len(wan.etat_cloud()["journal"])
        attendre(lambda: len(wan.etat_cloud()["journal"]) > avant, 10, "requête pas traitée")
        time.sleep(8)  # l'Edge abandonne l'attente (5 s) pendant que le retour est coupé
        wan.retablir()
        attendre(lambda: confirmes(tmp_path) == len(cles), 120, "file pas vidée")
    finally:
        arreter(edge)
    etat = verifier_zero_perte(wan, tmp_path, cles)
    rejeux = [p for p, code in etat["journal"] if code == 200]
    assert rejeux, "aucun rejeu : la confirmation n'a pas été perdue"


def test_coupure_pendant_l_envoi_d_un_segment(wan: FauxWan, tmp_path: Path) -> None:
    """Lien bridé, coupé au milieu du corps d'un gros segment : rien de tronqué n'est gardé."""
    wan.lancer_cloud("--panne-tous-les", "0")
    deposer(tmp_path, "video")
    gros = deposer(tmp_path, "segment", 0, "360p", contenu=os.urandom(3_000_000))
    cles = [EventId(NODE, VIDEO, None, None).key(), gros.cle]
    wan.brider(2000)  # 3 Mo à 2 Mbit/s : une douzaine de secondes de transfert
    edge = lancer_edge(wan, tmp_path, "--segments", "0")
    try:
        attendre(lambda: wan.etat_cloud()["en_cours"] > 0 or confirmes(tmp_path) >= 1, 30,
                 "segment pas commencé", pas_s=0.1)
        time.sleep(3)
        assert confirmes(tmp_path) <= 1, "segment arrivé avant la coupure : bridage sans effet"
        wan.couper("aller")
        time.sleep(15)
        wan.retablir()
        wan.brider(0)
        attendre(lambda: confirmes(tmp_path) == len(cles), 90, "segment jamais confirmé")
    finally:
        arreter(edge)
    verifier_zero_perte(wan, tmp_path, cles)


def test_arret_brutal_de_l_edge_pendant_une_coupure(wan: FauxWan, tmp_path: Path) -> None:
    """kill -9 de l'Edge pendant qu'il produit et envoie, deux fois pendant la coupure, une fois
    après ; chaque redémarrage vérifie le buffer et reprend."""
    wan.lancer_cloud("--panne-tous-les", "0")
    segments = 40
    cles = attendus(segments)
    options = ("--segments", str(segments), "--periode-s", "0.5")
    edge = lancer_edge(wan, tmp_path, *options)
    try:
        attendre(lambda: confirmes(tmp_path) >= 3, 30, "rien de confirmé avant la coupure")
        wan.couper("deux")
        for _ in range(2):
            time.sleep(4)
            arreter(edge, signal.SIGKILL)
            edge = lancer_edge(wan, tmp_path, *options)
        time.sleep(3)
        wan.retablir()
        attendre(lambda: confirmes(tmp_path) >= len(cles) // 2, 60, "pas de reprise")
        arreter(edge, signal.SIGKILL)
        edge = lancer_edge(wan, tmp_path, *options)
        attendre(lambda: confirmes(tmp_path) == len(cles), 120, "file pas vidée")
    finally:
        arreter(edge)
    verifier_zero_perte(wan, tmp_path, cles)


if __name__ == "__main__":  # lancement direct : python -m tests.test_pannes
    sys.exit(pytest.main([__file__, "-v"]))

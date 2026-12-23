"""Un essai complet sur le Compose de dev, puis son analyse (S6-1, critère de #34).

Durées du protocole × 0,15 (chauffe 45 s, nominal 90 s, coupure de 18 s, récupération 135 s
au plus, retour 45 s, vidange 270 s au plus). **Ce n'est pas une mesure** : le test vérifie que
le script enchaîne les phases, applique et retire la coupure dans l'espace de noms réseau de
`edge-a` (nftables, jamais sur la machine), exporte le dossier du point 10, et que l'analyse le
lit. Sans la machine d'observation, l'essai est marqué INVALIDE pour cette seule raison.

    VIDP_E2E=1 uv run pytest tests/e2e/test_essai_compose.py -v   # Docker, sudo et nft requis
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from experiments.analyseur import grandeurs
from experiments.analyseur.essai import PHASES, lire
from experiments.essai import plan
from experiments.essai.lancer import lancer
from experiments.essai.pilote import PiloteCompose

RACINE = Path(__file__).resolve().parents[2]
ACTIF = os.environ.get("VIDP_E2E") == "1"
PROJET = os.environ.get("VIDP_E2E_PROJET", "vidp-e2e")
ECHELLE = 0.15

pytestmark = pytest.mark.skipif(
    not ACTIF or shutil.which("docker") is None or shutil.which("nsenter") is None,
    reason="VIDP_E2E=1, Docker et nsenter requis")


def test_essai_hy_p1_puis_analyse(tmp_path: Path) -> None:
    pilote = PiloteCompose(RACINE, projet=PROJET, prometheus_url="http://127.0.0.1:9",
                           loki_url=None,
                           services=("postgres", "cloud", "camera", "edge-a", "edge-b"),
                           construire=os.environ.get("VIDP_E2E_BUILD", "1") != "0",
                           service_decodage=None)
    essai = plan.Essai("HY", "P1", 1, 1,
                       phases_s={k: v * ECHELLE for k, v in plan.PHASES_S.items()})
    try:
        dossier = lancer(essai, pilote, tmp_path, echelle=ECHELLE, videos={})
    finally:
        subprocess.run(pilote._compose("down", "-v", "--remove-orphans"), check=False)  # noqa: S603

    phases = json.loads((dossier / "phases.json").read_text())
    print(json.dumps(phases, indent=1, ensure_ascii=False))
    # Seule raison d'invalidité admise : pas de machine d'observation dans ce test.
    raisons = (dossier / "INVALIDE").read_text().splitlines()
    assert raisons and all("Prometheus" in r or "observation" in r or "horloge" in r
                           or "énergie" in r for r in raisons), raisons

    commandes = phases["commandes"]
    planifiee, appliquee, apres = commandes[0], commandes[1], commandes[-1]
    assert planifiee["planifiee_dans_s"] == pytest.approx(120 * ECHELLE)
    assert "nft -f" in appliquee["commande"] and "reject" in appliquee["etat"]
    assert apres["retire"] is True, apres

    e = lire(dossier)
    assert tuple(e.phases) == PHASES
    evts = grandeurs.evenements(e)
    pendant = [x for x in evts if x.node == "edge-a" and x.type == "360p"
               and e.phase(x.capture) == "perturbation"]
    assert pendant, "aucun segment capturé pendant la coupure n'est arrivé"
    # Capturés pendant la coupure, ils n'ont pu arriver qu'après le retrait.
    assert min(x.recu for x in pendant) >= e.phases["perturbation"][1] - 1
    assert all(p.total == 0 for (n, v), p in grandeurs.pertes(e).items()
               if v in ("360p", "480p")), grandeurs.pertes(e)

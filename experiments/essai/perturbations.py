"""Commandes des perturbations (protocole, point 3), sans les exécuter.

- P1 : nftables rejette tout le trafic de la carte de l'Edge, dans les deux sens, y compris le
  trafic des pods relayé par la machine (chaîne `forward` : sous k3s, le trafic de l'Edge sort
  d'un pod). La caméra passe par l'interface locale (`lo`) et n'est pas touchée.
- P2, P3 : `tc qdisc replace dev <carte> root netem rate <débit>` (sortie seulement).
- P4 : `stress-ng --cpu 1 --timeout <durée>` dans un conteneur à part ; il s'arrête seul.

Le retrait est **planifié sur l'Edge lui-même avant l'application** (pendant une coupure, le
poste de contrôle ne joint plus l'Edge). `cible` (développement seulement) restreint la règle à
une adresse : dans le Compose de dev, la caméra est un autre conteneur, joint par la même carte.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass

from experiments.essai.plan import PERTURBATIONS

TABLE = "vidp_essai"
UNITE = "vidp-essai-retrait"
# ghcr.io/colinianking/stress-ng (image de l'auteur de stress-ng), désignée par son empreinte.
IMAGE_STRESS = ("ghcr.io/colinianking/stress-ng@sha256:"
                "d1f3494e2334ba1b8495ef2786b52da461781bc58409b1de3b20f879bc637c38")


@dataclass(frozen=True)
class Commandes:
    appliquer: str  # commande shell
    retirer: str | None  # None : la perturbation s'arrête seule (P4)
    etat: str  # lecture de l'état réel, juste après chaque commande


def nft_coupure(carte: str, cible: str | None = None) -> str:
    """Script nft de la coupure : table à part, supprimée d'un coup au retrait."""
    entree = f'iifname "{carte}"' + (f" ip saddr {cible}" if cible else "")
    sortie = f'oifname "{carte}"' + (f" ip daddr {cible}" if cible else "")
    return (f"table inet {TABLE} {{\n"
            f"  chain entree {{ type filter hook input priority -10; policy accept; "
            f"{entree} reject; }}\n"
            f"  chain sortie {{ type filter hook output priority -10; policy accept; "
            f"{sortie} reject; }}\n"
            f"  chain relais {{ type filter hook forward priority -10; policy accept; "
            f"{entree} reject; {sortie} reject; }}\n"
            "}\n")


def commandes(code: str, carte: str, cible: str | None = None, duree_s: float | None = None,
              lancer_conteneur: str = "docker run -d --rm --name vidp-stress") -> Commandes:
    """Commandes d'application, de retrait et de lecture de l'état d'une perturbation."""
    p = PERTURBATIONS[code]
    duree = int(round(duree_s if duree_s is not None else p.duree_s))
    if p.genre == "coupure":
        script = shlex.quote(nft_coupure(carte, cible))
        return Commandes(f"printf %s {script} | nft -f -",
                         f"nft delete table inet {TABLE}",
                         f"nft list table inet {TABLE} 2>&1 || true")
    if p.genre == "debit":
        return Commandes(f"tc qdisc replace dev {carte} root netem rate {p.debit}",
                         f"tc qdisc del dev {carte} root",
                         f"tc qdisc show dev {carte}")
    return Commandes(f"{lancer_conteneur} {IMAGE_STRESS} --cpu 1 --timeout {duree}s",
                     None, "ps -eo pid,etimes,args | grep [s]tress-ng || true")


def planifier(commande: str, delai_s: float, avec_systemd: bool = True) -> str:
    """Commande qui exécute `commande` dans `delai_s` secondes, sans dépendre du réseau.

    Avec systemd : un minuteur transitoire (précision de 100 ms). Sinon (conteneur de dev) :
    un processus détaché qui dort puis exécute.
    """
    if avec_systemd:
        return (f"systemd-run --unit={UNITE} --on-active={delai_s:.3f}s "
                f"--timer-property=AccuracySec=100ms /bin/sh -c {shlex.quote(commande)}")
    return (f"nohup setsid /bin/sh -c {shlex.quote(f'sleep {delai_s:.3f}; {commande}')}"
            " >/dev/null 2>&1 &")

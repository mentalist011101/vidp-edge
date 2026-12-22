"""Exporteur eBPF du réseau (S4-2 b, D8) : octets par destination, retransmissions, aller-retour.

Lance `bpftrace reseau.bt` (sortie JSON, un relevé toutes les 5 s) et expose sur `/metrics` :
- `vidp_reseau_octets_envoyes_total{interface,source,destination}` : octets remis aux cartes
  réseau listées dans EBPF_INTERFACES (niveau IP, en-têtes compris) ;
- `vidp_reseau_retransmissions_total{source,destination}` : segments TCP renvoyés ;
- `vidp_reseau_srtt_secondes{source,destination}` : temps d'aller-retour lissé de TCP (moyenne
  des connexions qui ont reçu un accusé pendant les 5 dernières secondes).

Les adresses deviennent des noms de nœuds (EBPF_NOEUDS : `cloud,edge-a` résolus par DNS, ou
`cloud=10.0.0.5`) ; toute autre adresse est comptée sous `autre`. Le nombre de séries reste
borné, et les octets vers le Cloud (WAN) se lisent à part de ceux vers l'observation.

Sans dépendance hors de la bibliothèque standard et de `prometheus_client` (paquet Ubuntu), pour
tourner dans une image minimale. Si bpftrace s'arrête, l'exporteur s'arrête aussi : le conteneur
est relancé.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from prometheus_client import start_http_server
from prometheus_client.core import REGISTRY, CounterMetricFamily, GaugeMetricFamily

log = logging.getLogger("ebpf")

AUTRE = "autre"
SCRIPT = Path(__file__).with_name("reseau.bt")


@dataclass
class Releve:
    """Dernier état des tables de bpftrace (valeurs cumulées depuis son lancement)."""

    octets: dict[tuple[str, str, str], int] = field(default_factory=dict)
    retransmissions: dict[tuple[str, str], int] = field(default_factory=dict)
    srtt_us: dict[tuple[str, str], int] = field(default_factory=dict)

    def lire(self, ligne: str) -> None:
        """Prend en compte une ligne de `bpftrace -f json` ; ignore ce qui n'est pas une table."""
        try:
            message = json.loads(ligne)
        except ValueError:
            return  # lignes vides des tables encore vides
        if not isinstance(message, dict) or message.get("type") != "map":
            return
        for nom, table in message.get("data", {}).items():
            cles = {tuple(cle.split(",")): int(valeur) for cle, valeur in table.items()}
            if nom == "@octets":
                self.octets = {c: v for c, v in cles.items() if len(c) == 3}
            elif nom == "@retransmissions":
                self.retransmissions = {c: v for c, v in cles.items() if len(c) == 2}
            elif nom == "@srtt_us":
                self.srtt_us = {c: v for c, v in cles.items() if len(c) == 2}


def lire_noeuds(texte: str) -> list[tuple[str, str | None]]:
    """`cloud,edge-a=10.0.0.2` → [("cloud", None), ("edge-a", "10.0.0.2")]."""
    noeuds = []
    for element in filter(None, (e.strip() for e in texte.split(","))):
        nom, _, adresse = element.partition("=")
        noeuds.append((nom.strip(), adresse.strip() or None))
    return noeuds


def resoudre(noeuds: Iterable[tuple[str, str | None]]) -> dict[str, str]:
    """Adresse IPv4 → nom de nœud ; un nom que le DNS ne connaît pas (encore) est passé."""
    noms: dict[str, str] = {}
    for nom, adresse in noeuds:
        if adresse:
            noms[adresse] = nom
            continue
        try:
            for info in socket.getaddrinfo(nom, None, socket.AF_INET):
                noms[str(info[4][0])] = nom
        except OSError:
            continue
    return noms


def agreger(releve: Releve, interfaces: set[str], noms: dict[str, str]) -> dict[str, dict]:
    """Regroupe les adresses par nœud ; seules les interfaces listées comptent pour les octets."""
    def n(adresse: str) -> str:
        return noms.get(adresse, AUTRE)

    octets: dict[tuple[str, str, str], int] = defaultdict(int)
    for (interface, source, destination), valeur in releve.octets.items():
        if interface in interfaces:
            octets[interface, n(source), n(destination)] += valeur
    retransmissions: dict[tuple[str, str], int] = defaultdict(int)
    for (source, destination), valeur in releve.retransmissions.items():
        retransmissions[n(source), n(destination)] += valeur
    srtt: dict[tuple[str, str], list[int]] = defaultdict(list)
    for (source, destination), valeur in releve.srtt_us.items():
        srtt[n(source), n(destination)].append(valeur)
    return {
        "octets": dict(octets),
        "retransmissions": dict(retransmissions),
        "srtt_s": {c: sum(v) / len(v) / 1e6 for c, v in srtt.items()},
    }


class Collecteur:
    """Collecteur Prometheus : métriques calculées à chaque lecture de /metrics."""

    def __init__(self, releve: Releve, interfaces: set[str],
                 noeuds: list[tuple[str, str | None]], resolution_s: float = 60.0) -> None:
        self.releve = releve
        self.interfaces = interfaces
        self.noeuds = noeuds
        self.resolution_s = resolution_s
        self._noms: dict[str, str] = {}
        self._resolu = float("-inf")

    def noms(self) -> dict[str, str]:
        # Résolution renouvelée : une adresse de conteneur change quand il redémarre.
        if time.monotonic() - self._resolu >= self.resolution_s:
            self._noms = resoudre(self.noeuds)
            self._resolu = time.monotonic()
        return self._noms

    def collect(self) -> Iterator[CounterMetricFamily | GaugeMetricFamily]:
        valeurs = agreger(self.releve, self.interfaces, self.noms())
        octets = CounterMetricFamily(
            "vidp_reseau_octets_envoyes", "Octets remis à la carte réseau (niveau IP, eBPF)",
            labels=["interface", "source", "destination"])
        for cle, valeur in sorted(valeurs["octets"].items()):
            octets.add_metric(list(cle), valeur)
        yield octets
        retransmissions = CounterMetricFamily(
            "vidp_reseau_retransmissions", "Segments TCP renvoyés (eBPF)",
            labels=["source", "destination"])
        for cle, valeur in sorted(valeurs["retransmissions"].items()):
            retransmissions.add_metric(list(cle), valeur)
        yield retransmissions
        srtt = GaugeMetricFamily(
            "vidp_reseau_srtt_secondes", "Temps d'aller-retour lissé de TCP (eBPF)",
            labels=["source", "destination"])
        for cle, valeur in sorted(valeurs["srtt_s"].items()):
            srtt.add_metric(list(cle), valeur)
        yield srtt


def suivre(lignes: Iterable[str], releve: Releve) -> None:
    for ligne in lignes:
        releve.lire(ligne)


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format='{"niveau": "%(levelname)s", "message": "%(message)s"}')
    interfaces = {i.strip() for i in os.environ.get("EBPF_INTERFACES", "eth0").split(",")
                  if i.strip()}
    noeuds = lire_noeuds(os.environ.get("EBPF_NOEUDS", ""))
    port = int(os.environ.get("EBPF_PORT", "9435"))
    releve = Releve()
    REGISTRY.register(Collecteur(releve, interfaces, noeuds))
    bpftrace = subprocess.Popen(  # noqa: S603
        [os.environ.get("EBPF_BPFTRACE", "bpftrace"), "-f", "json", str(SCRIPT)],
        stdout=subprocess.PIPE, text=True, bufsize=1)
    assert bpftrace.stdout is not None  # noqa: S101
    start_http_server(port)
    log.info("exporteur eBPF prêt sur le port %d (interfaces : %s)", port, ",".join(interfaces))
    lecteur = threading.Thread(target=suivre, args=(bpftrace.stdout, releve), daemon=True)
    lecteur.start()
    code = bpftrace.wait()
    log.error("bpftrace s'est arrêté (code %d)", code)
    return code or 1


if __name__ == "__main__":
    sys.exit(main())

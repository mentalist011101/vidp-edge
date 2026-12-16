"""Banc de faux WAN pour les tests de panne (S2-4) : deux espaces de noms réseau et un câble veth.

    netns « edge »  10.98.N.1 ──── veth ────  10.98.N.2  netns « cloud »

Les deux extrémités sont dans des espaces de noms de test : le réseau de la machine n'est jamais
touché (CLAUDE.md, section 5). Un espace de noms réseau est une pile réseau isolée dans le même
noyau (comme celle d'un conteneur) ; une paire veth est un câble virtuel entre deux d'entre eux.
Le système de fichiers, lui, reste partagé : un envoyeur lancé dans l'espace « edge » écrit dans
le même buffer que le test.

- Coupure : règle nftables « drop » sur la sortie de la carte veth (perte silencieuse, comme
  `netem loss 100%`). Le noyau de la VM de développement n'a ni netem ni l'action « drop » de tc
  (CONFIG_NET_SCH_NETEM, CONFIG_NET_ACT_GACT absents) ; les VM Ubuntu 24.04 du pire cas les ont.
- Bridage du débit : `tc qdisc … tbf` sur la carte veth de l'Edge.

Il faut être root, avec `ip`, `tc` et `nft` (paquets iproute2 et nftables). `disponible()` le
vérifie ; les tests qui utilisent le banc sont ignorés sinon.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

RACINE_DEPOT = Path(__file__).resolve().parent.parent
PORT = 8000  # port du faux Cloud dans l'espace « cloud »
IP = shutil.which("ip") or "/usr/sbin/ip"
_numeros = itertools.count()


def _ip(*args: str, ns: str | None = None, verifier: bool = True) -> None:
    commande = [IP, *(["-n", ns] if ns else []), *args]
    subprocess.run(commande, check=verifier, capture_output=True)  # noqa: S603


def _dans(ns: str, *args: str, verifier: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run([IP, "netns", "exec", ns, *args],  # noqa: S603
                          check=verifier, capture_output=True)


def disponible() -> str | None:
    """None si le banc peut tourner, sinon la raison (pour pytest.skip)."""
    if os.geteuid() != 0:
        return "banc de faux WAN : root nécessaire"
    for outil in ("ip", "tc", "nft"):
        if shutil.which(outil) is None:
            return f"banc de faux WAN : {outil} absent (apt install iproute2 nftables)"
    return None


@dataclass
class FauxWan:
    ns_edge: str
    ns_cloud: str
    carte_edge: str
    carte_cloud: str
    ip_edge: str
    ip_cloud: str

    def executer(self, cote: str, commande: Sequence[str], **kw: object) -> subprocess.Popen:
        """Lance un processus dans l'espace « edge » ou « cloud » (PYTHONPATH = dépôt)."""
        ns = self.ns_edge if cote == "edge" else self.ns_cloud
        env = {**os.environ, "PYTHONPATH": str(RACINE_DEPOT), **kw.pop("env", {})}
        return subprocess.Popen([IP, "netns", "exec", ns, *commande],  # noqa: S603
                                env=env, cwd=RACINE_DEPOT, **kw)

    def python(self, cote: str, *args: str, **kw: object) -> subprocess.Popen:
        return self.executer(cote, [sys.executable, *args], **kw)

    @property
    def url_cloud(self) -> str:
        return f"http://{self.ip_cloud}:{PORT}"

    def lancer_cloud(self, *options: str) -> subprocess.Popen:
        """Faux Cloud (tests.outils_envoi) dans l'espace « cloud » ; attend qu'il réponde."""
        p = self.python("cloud", "-m", "tests.outils_envoi", "--hote", self.ip_cloud,
                        "--port", str(PORT), *options, stderr=subprocess.DEVNULL)
        attendre(lambda: self.joindre("cloud") is not None, 15, "faux Cloud pas démarré")
        return p

    def joindre(self, cote: str, chemin: str = "/__etat", delai_s: float = 1.0) -> dict | None:
        """GET vers le faux Cloud depuis un côté du WAN ; None si pas de réponse à temps."""
        script = ("import sys, urllib.request as u; "
                  "print(u.urlopen(sys.argv[1], timeout=float(sys.argv[2])).read().decode())")
        p = self.python(cote, "-c", script, self.url_cloud + chemin, str(delai_s),
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        sortie, _ = p.communicate(timeout=delai_s + 10)
        return json.loads(sortie) if p.returncode == 0 else None

    def etat_cloud(self) -> dict:
        """Journal et empreintes reçues du faux Cloud, lus depuis son propre côté."""
        etat = self.joindre("cloud", delai_s=5)
        assert etat is not None, "faux Cloud injoignable depuis son espace de noms"
        return etat

    # Pannes

    def couper(self, sens: str = "deux") -> None:
        """Perte de 100 % des paquets : « aller » (Edge → Cloud), « retour » ou « deux »."""
        if sens in ("aller", "deux"):
            self._bloquer(self.ns_edge, self.carte_edge)
        if sens in ("retour", "deux"):
            self._bloquer(self.ns_cloud, self.carte_cloud)

    def retablir(self) -> None:
        for ns in (self.ns_edge, self.ns_cloud):
            _dans(ns, "nft", "delete", "table", "inet", "vidp_wan", verifier=False)

    def brider(self, debit_kbit: int, latence_ms: int = 400) -> None:
        """Débit maximal de l'Edge vers le Cloud (tbf). `debit_kbit` = 0 : retire le bridage."""
        _dans(self.ns_edge, "tc", "qdisc", "del", "dev", self.carte_edge, "root", verifier=False)
        if debit_kbit:
            _dans(self.ns_edge, "tc", "qdisc", "add", "dev", self.carte_edge, "root", "tbf",
                  "rate", f"{debit_kbit}kbit", "burst", "32kbit", "latency", f"{latence_ms}ms")

    def _bloquer(self, ns: str, carte: str) -> None:
        _dans(ns, "nft", "add", "table", "inet", "vidp_wan")
        _dans(ns, "nft", "add", "chain", "inet", "vidp_wan", "sortie",
              "{ type filter hook output priority 0; policy accept; }")
        _dans(ns, "nft", "add", "rule", "inet", "vidp_wan", "sortie", "oifname", carte, "drop")


def attendre(condition: Callable[[], object], delai_s: float, message: str,
             pas_s: float = 0.2) -> None:
    limite = time.monotonic() + delai_s
    while not condition():
        assert time.monotonic() < limite, message
        time.sleep(pas_s)


@contextmanager
def faux_wan() -> Iterator[FauxWan]:
    """Crée le faux WAN ; le détruit à la sortie (processus des espaces de noms compris)."""
    n = (os.getpid() + next(_numeros)) % 250 + 1
    suffixe = f"{os.getpid() % 10000}-{n}"
    wan = FauxWan(ns_edge=f"vidp-t-edge-{suffixe}", ns_cloud=f"vidp-t-cloud-{suffixe}",
                  carte_edge=f"vte{n}", carte_cloud=f"vtc{n}",
                  ip_edge=f"10.98.{n}.1", ip_cloud=f"10.98.{n}.2")
    try:
        for ns in (wan.ns_edge, wan.ns_cloud):
            _ip("netns", "add", ns)
            _ip("link", "set", "lo", "up", ns=ns)
        _ip("link", "add", wan.carte_edge, "type", "veth", "peer", "name", wan.carte_cloud)
        _ip("link", "set", wan.carte_edge, "netns", wan.ns_edge)
        _ip("link", "set", wan.carte_cloud, "netns", wan.ns_cloud)
        _ip("addr", "add", f"{wan.ip_edge}/24", "dev", wan.carte_edge, ns=wan.ns_edge)
        _ip("addr", "add", f"{wan.ip_cloud}/24", "dev", wan.carte_cloud, ns=wan.ns_cloud)
        _ip("link", "set", wan.carte_edge, "up", ns=wan.ns_edge)
        _ip("link", "set", wan.carte_cloud, "up", ns=wan.ns_cloud)
        yield wan
    finally:
        for ns in (wan.ns_edge, wan.ns_cloud):
            pids = subprocess.run([IP, "netns", "pids", ns],  # noqa: S603
                                  capture_output=True, text=True).stdout.split()
            for pid in pids:
                try:
                    os.kill(int(pid), 9)
                except ProcessLookupError:
                    pass
            _ip("netns", "del", ns, verifier=False)  # supprime aussi la paire veth

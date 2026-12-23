"""Pilotage des machines pendant un essai : une interface, deux réalisations.

- `PiloteCompose` : le Compose de développement, sur une seule machine. Sert à vérifier le
  script avec des durées raccourcies ; **jamais une mesure** (D12 : une VM par rôle). Les
  perturbations s'appliquent dans l'espace de noms réseau du conteneur `edge-a` (jamais au
  réseau de la machine), restreintes à l'adresse du Cloud, car la caméra est un autre conteneur.
- `PiloteK3s` : le déploiement de #175 (k3s, Ansible), piloté depuis le poste de contrôle par
  SSH ; `k3s kubectl` sur le serveur (Cloud). Les perturbations portent sur toute la carte
  réseau de `edge-a` (protocole, point 3). Prometheus et Loki, qui n'écoutent que les machines
  de l'inventaire, sont lus par un tunnel SSH vers l'observation (#187).

Toutes les commandes passent par un `Executeur`, remplaçable dans les tests.
"""

from __future__ import annotations

import json
import shlex
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from experiments.essai import perturbations

EDGES = ("edge-a", "edge-b")  # tous les Edge possibles ; un essai n'en utilise que certains
EDGE_MESURE = "edge-a"  # seul Edge mesuré (protocole, point 1, révisé par #207)
# Volumes vidés à la remise à zéro (point 4) : buffers des Edge, base et fichiers du Cloud.
VOLUMES_COMPOSE = ("pgdata", "cloud-media", "cloud-travail", "edge-a-buffer", "edge-b-buffer",
                   "edge-a-imports", "edge-b-imports")
SERVICES_APPLI = ("postgres", "cloud", "cloud-worker", "camera", "edge-a", "edge-b")

# Lu dans le conteneur de l'Edge (Python présent) : éléments en attente dans le buffer.
_ATTENTE_EDGE = ("import sqlite3;c=sqlite3.connect('file:/data/buffer/buffer.sqlite3?mode=ro',"
                 "uri=True);print(c.execute(\"SELECT count(*) FROM elements WHERE etat IN "
                 "('en_attente','differe')\").fetchone()[0])")
# Copie cohérente de la base du buffer (API de sauvegarde de SQLite), écrite sur la sortie.
_COPIE_BUFFER = ("import sqlite3,sys,tempfile;d=tempfile.mktemp(dir='/tmp');"
                 "s=sqlite3.connect('file:/data/buffer/buffer.sqlite3?mode=ro',uri=True);"
                 "t=sqlite3.connect(d);s.backup(t);t.close();"
                 "sys.stdout.buffer.write(open(d,'rb').read())")
# politique.json n'existe qu'après la première décision : « {} » sinon.
_POLITIQUE = "cat /data/buffer/politique.json 2>/dev/null || echo '{}'"
VERIFIER_SEGMENTS = Path(__file__).with_name("verifier_segments.py")
TABLES = ("videos", "segments", "sous_titres", "recus", "travaux", "substitutions")


@dataclass
class Resultat:
    code: int
    sortie: bytes
    erreur: str = ""

    @property
    def texte(self) -> str:
        return self.sortie.decode(errors="replace")


class Executeur(Protocol):
    def __call__(self, argv: list[str], entree: bytes | None = None,
                 delai_s: float = 120) -> Resultat: ...


def executeur_local(argv: list[str], entree: bytes | None = None,
                    delai_s: float = 120) -> Resultat:
    r = subprocess.run(argv, input=entree, capture_output=True, timeout=delai_s,  # noqa: S603
                       check=False)
    return Resultat(r.returncode, r.stdout, r.stderr.decode(errors="replace"))


def instant_docker(texte: str) -> float:
    """« 2027-01-12T09:00:00.123456789Z » (docker, nanosecondes) → secondes epoch."""
    t = texte.strip().rstrip("Z")
    if "." in t:
        base, frac = t.split(".", 1)
        t = f"{base}.{frac[:6]}"
    return datetime.fromisoformat(t + "+00:00").timestamp()


class Pilote(Protocol):
    nom: str
    edges: tuple[str, ...]  # Edge de l'essai : (« edge-a »,) sauf répétition à deux Edge

    def remise_a_zero(self, variables: dict[str, str]) -> None: ...
    def demarrage_cameras(self) -> dict[str, float]: ...
    def arreter_cameras(self) -> None: ...
    def sur_edge(self, edge: str, commande: str) -> Resultat: ...
    def planifier_sur_edge(self, edge: str, delai_s: float, commande: str) -> Resultat: ...
    def commandes(self, code: str, edge: str, duree_s: float) -> perturbations.Commandes: ...
    def sql_csv(self, requete: str) -> str: ...
    def en_attente(self) -> dict[str, int]: ...
    def copie_buffer(self, edge: str) -> bytes: ...
    def politique(self, edge: str) -> bytes: ...
    def verifier_segments(self) -> str: ...
    def configuration(self) -> dict[str, dict]: ...
    def machines(self) -> dict[str, dict]: ...
    def empreintes_videos(self) -> dict[str, str]: ...
    def observation(self) -> AbstractContextManager[tuple[str, str | None]]: ...


def requete_copie(table: str) -> str:
    if table not in TABLES:
        raise ValueError(f"table inconnue : {table}")
    return f"COPY (SELECT * FROM {table}) TO STDOUT WITH CSV HEADER"  # noqa: S608 (liste fixe)


_MACHINE = ("printf '{\"processeur\":\"%s\",\"vcpu\":%s,\"memoire_ko\":%s,\"noyau\":\"%s\","
            "\"nom\":\"%s\"}' \"$(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2 | xargs)\" "
            "\"$(nproc)\" \"$(awk '/MemTotal/{print $2}' /proc/meminfo)\" \"$(uname -r)\" "
            "\"$(hostname)\"")


# --- Compose de développement -------------------------------------------------------------


@dataclass
class PiloteCompose:
    """Compose de dev. `fichiers` : docker-compose.dev.yml puis le fichier de l'essai."""

    racine: Path
    projet: str = "vidp-essai"
    prometheus_url: str = "http://127.0.0.1:9090"
    loki_url: str | None = "http://127.0.0.1:3100"
    executer: Executeur = executeur_local
    sudo: list[str] = field(default_factory=lambda: ["sudo", "-n"])
    nom: str = "compose"
    services: tuple[str, ...] = SERVICES_APPLI
    construire: bool = True  # False : images déjà construites (CI)
    service_decodage: str | None = "cloud-worker"  # conteneur qui a ffmpeg et les médias
    edges: tuple[str, ...] = (EDGE_MESURE,)  # (« edge-a », « edge-b ») : répétition à deux Edge
    _surcharge: Path | None = None

    def __post_init__(self) -> None:
        _verifier_edges(self.edges)
        # Un Edge absent de l'essai n'est pas démarré.
        self.services = tuple(s for s in self.services if s not in EDGES or s in self.edges)

    @contextmanager
    def observation(self) -> Iterator[tuple[str, str | None]]:
        yield self.prometheus_url, self.loki_url

    def _compose(self, *args: str) -> list[str]:
        fichiers = ["-f", str(self.racine / "docker-compose.dev.yml")]
        if self._surcharge:
            fichiers += ["-f", str(self._surcharge)]
        return ["docker", "compose", "-p", self.projet, *fichiers, *args]

    def _ok(self, argv: list[str], entree: bytes | None = None, delai_s: float = 600) -> Resultat:
        r = self.executer(argv, entree, delai_s)
        if r.code != 0:
            raise RuntimeError(f"{shlex.join(argv)} : {r.erreur.strip()[-500:]}")
        return r

    def ecrire_surcharge(self, variables: dict[str, str], dossier: Path) -> Path:
        """Variables du mode pour chaque Edge (point 2), dans un fichier Compose à part."""
        env = {"environment": variables}
        self._surcharge = dossier / "docker-compose.essai.json"
        self._surcharge.write_text(json.dumps({"services": {e: env for e in self.edges}},
                                              indent=1))
        return self._surcharge

    def remise_a_zero(self, variables: dict[str, str]) -> None:
        self._ok(self._compose("rm", "-s", "-f", *self.services))
        for v in VOLUMES_COMPOSE:
            self.executer(["docker", "volume", "rm", "-f", f"{self.projet}_{v}"])
        construction = [] if self.construire else ["--no-build"]
        self._ok(self._compose("up", "-d", "--wait", *construction, *self.services),
                 delai_s=900)

    def _conteneur(self, service: str) -> str:
        return self._ok(self._compose("ps", "-q", service)).texte.strip()

    def demarrage_cameras(self) -> dict[str, float]:
        """Une seule caméra pour tous les Edge dans le Compose : même instant."""
        brut = self._ok(["docker", "inspect", "-f", "{{.State.StartedAt}}",
                         self._conteneur("camera")]).texte
        return dict.fromkeys(self.edges, instant_docker(brut))

    def arreter_cameras(self) -> None:
        """Gèle les ffmpeg de diffusion (SIGSTOP) : plus rien n'est produit, et MediaMTX ne
        relance pas la diffusion (son processus n'est pas mort)."""
        self._ok(self._compose("exec", "-T", "camera", "sh", "-c",
                               "kill -STOP $(pidof ffmpeg)"))

    def _pid(self, service: str) -> str:
        return self._ok(["docker", "inspect", "-f", "{{.State.Pid}}",
                         self._conteneur(service)]).texte.strip()

    def sur_edge(self, edge: str, commande: str) -> Resultat:
        """Dans l'espace de noms réseau du conteneur de l'Edge (nsenter), jamais sur l'hôte."""
        return self.executer([*self.sudo, "nsenter", "-t", self._pid(edge), "-n", "sh", "-c",
                              commande])

    def planifier_sur_edge(self, edge: str, delai_s: float, commande: str) -> Resultat:
        nsenter = f"nsenter -t {self._pid(edge)} -n sh -c {shlex.quote(commande)}"
        return self.executer([*self.sudo, "sh", "-c",
                              perturbations.planifier(nsenter, delai_s, avec_systemd=False)])

    def cible(self) -> str:
        brut = self._ok(["docker", "inspect", "-f",
                         "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}",
                         self._conteneur("cloud")]).texte
        return brut.split()[0]

    def commandes(self, code: str, edge: str, duree_s: float) -> perturbations.Commandes:
        return perturbations.commandes(code, "eth0", self.cible(), duree_s,
                                       "docker run -d --rm --name vidp-stress")

    def sql_csv(self, requete: str) -> str:
        return self._ok(self._compose("exec", "-T", "postgres", "psql", "-U", "vidp", "-d",
                                      "vidp", "-c", requete)).texte

    def _exec_edge(self, edge: str, code: str) -> Resultat:
        return self._ok(self._compose("exec", "-T", edge, "python", "-c", code))

    def en_attente(self) -> dict[str, int]:
        sortie = {e: int(self._exec_edge(e, _ATTENTE_EDGE).texte.strip() or 0)
                  for e in self.edges}
        sortie["cloud"] = int(self.sql_csv(
            "COPY (SELECT count(*) FROM travaux WHERE etat IN ('en_attente','en_cours')) "
            "TO STDOUT").strip() or 0)
        return sortie

    def copie_buffer(self, edge: str) -> bytes:
        return self._exec_edge(edge, _COPIE_BUFFER).sortie

    def politique(self, edge: str) -> bytes:
        return self._ok(self._compose("exec", "-T", edge, "sh", "-c", _POLITIQUE)).sortie

    def verifier_segments(self) -> str:
        if self.service_decodage is None:
            return "node,video,variante,numero,decodable,duree_s\n"
        return self._ok(self._compose("exec", "-T", self.service_decodage, "python", "-"),
                        VERIFIER_SEGMENTS.read_bytes(), delai_s=1800).texte

    def configuration(self) -> dict[str, dict]:
        sortie = {}
        for service in self.services:
            env = json.loads(self._ok(["docker", "inspect", "-f", "{{json .Config.Env}}",
                                       self._conteneur(service)]).texte)
            sortie[service] = env
        return sortie

    def machines(self) -> dict[str, dict]:
        return {"dev": json.loads(self._ok(["sh", "-c", _MACHINE]).texte)}

    def empreintes_videos(self) -> dict[str, str]:
        r = self._ok(self._compose("exec", "-T", "camera", "sh", "-c",
                                   "sha256sum /videos/*.mp4 2>/dev/null || true"))
        return {Path(ligne.split()[1]).name: ligne.split()[0]
                for ligne in r.texte.splitlines() if ligne.strip()}


# --- k3s sur les VM (#175) ----------------------------------------------------------------


@dataclass
class PiloteK3s:
    """Déploiement de #175. `hotes` : nom de machine → adresse SSH (inventaire Ansible).

    Les Edge de l'essai sont ceux de `hotes` : `edge-a` seul pour la campagne (point 1) ;
    `edge-b` en plus pour une répétition à deux Edge, dont les chiffres ne sont pas comptés.
    """

    hotes: dict[str, str]
    cartes: dict[str, str]  # Edge → carte réseau (protocole : toute la carte)
    utilisateur: str = "ubuntu"
    espace: str = "vidp"
    executer: Executeur = executeur_local
    remettre_variables: list[str] | None = None  # commande Ansible du mode (voir README)
    manifeste: str = "/var/lib/rancher/k3s/server/manifests/vidp.yaml"  # services_manifeste
    nom: str = "k3s"

    def __post_init__(self) -> None:
        _verifier_edges(self.edges)
        sans_carte = [e for e in self.edges if e not in self.cartes]
        if sans_carte:
            raise ValueError(f"carte réseau inconnue pour {', '.join(sans_carte)} (« cartes »)")

    @property
    def edges(self) -> tuple[str, ...]:
        return tuple(e for e in EDGES if e in self.hotes)

    def _ssh(self, machine: str, commande: str, entree: bytes | None = None,
             delai_s: float = 600) -> Resultat:
        return self.executer(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                              f"{self.utilisateur}@{self.hotes[machine]}", commande],
                             entree, delai_s)

    def _ok(self, machine: str, commande: str, entree: bytes | None = None,
            delai_s: float = 600) -> Resultat:
        r = self._ssh(machine, commande, entree, delai_s)
        if r.code != 0:
            raise RuntimeError(f"{machine} : {commande} : {r.erreur.strip()[-500:]}")
        return r

    def _kubectl(self, *args: str, entree: bytes | None = None,
                 delai_s: float = 600) -> Resultat:
        return self._ok("cloud", "sudo k3s kubectl -n " + self.espace + " " + shlex.join(args),
                        entree, delai_s)

    def remise_a_zero(self, variables: dict[str, str]) -> None:
        """Procédure de A (#187) : variables du mode par Ansible, applications à 0, tables
        vidées, PVC supprimés (local-path efface leurs dossiers), manifeste réappliqué."""
        if self.remettre_variables:
            # Valeurs en chaînes : l'env d'un conteneur n'accepte pas de booléen ni de nombre.
            mode = {"edge_env_essai": {k: str(v) for k, v in variables.items()}}
            r = self.executer([*self.remettre_variables, "-e", json.dumps(mode)], None, 1800)
            if r.code != 0:
                raise RuntimeError(f"Ansible : {r.erreur.strip()[-500:]}")
        applis = ["cloud", "cloud-worker", *self.edges]
        self._kubectl("scale", "deployment", *applis, "--replicas=0")
        for app in ("cloud", "cloud-worker", "edge"):
            # Selon la version, « plus aucun pod » est une erreur de kubectl : c'est le but ici.
            commande = shlex.join(["wait", "--for=delete", "pod", "-l", f"app={app}",
                                   "--timeout=300s"])
            r = self._ssh("cloud", f"sudo k3s kubectl -n {self.espace} {commande}", delai_s=360)
            if r.code != 0 and "no matching resources" not in r.erreur:
                raise RuntimeError(f"cloud : kubectl {commande} : {r.erreur.strip()[-500:]}")
        self.sql_csv(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE")
        self._kubectl("delete", "pvc", *[f"{e}-buffer" for e in self.edges], "cloud-media",
                      "cloud-travail", "--wait=true", "--timeout=300s", delai_s=360)
        self._ok("cloud", f"sudo k3s kubectl apply -f {shlex.quote(self.manifeste)}")
        for d in ["postgres", "nginx-mtls", *applis]:
            self._kubectl("rollout", "status", f"deployment/{d}", "--timeout=900s",
                          delai_s=960)

    @contextmanager
    def observation(self) -> Iterator[tuple[str, str | None]]:
        """Tunnel SSH vers Prometheus (9090) et Loki (3100) de l'observation, ports locaux
        libres ; fermé à la sortie."""
        prom, loki = _port_libre(), _port_libre()
        commande = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
                    "-L", f"127.0.0.1:{prom}:127.0.0.1:9090",
                    "-L", f"127.0.0.1:{loki}:127.0.0.1:3100",
                    f"{self.utilisateur}@{self.hotes['observation']}"]
        tunnel = subprocess.Popen(commande, stdout=subprocess.DEVNULL,  # noqa: S603
                                  stderr=subprocess.PIPE)
        try:
            _attendre_port(prom, tunnel)
            yield f"http://127.0.0.1:{prom}", f"http://127.0.0.1:{loki}"
        finally:
            tunnel.terminate()
            tunnel.wait(10)

    def demarrage_cameras(self) -> dict[str, float]:
        """Démarrage du conteneur `camera` de chaque pod d'Edge (précision : la seconde)."""
        sortie = {}
        for edge in self.edges:
            pods = json.loads(self._kubectl("get", "pod", "-l", f"app=edge,noeud={edge}",
                                            "-o", "json").texte)["items"]
            etats = {c["name"]: c for c in pods[0]["status"]["containerStatuses"]}
            sortie[edge] = instant_docker(etats["camera"]["state"]["running"]["startedAt"])
        return sortie

    def arreter_cameras(self) -> None:
        for edge in self.edges:
            self._kubectl("exec", f"deployment/{edge}", "-c", "camera", "--", "sh", "-c",
                          "kill -STOP $(pidof ffmpeg)")

    def sur_edge(self, edge: str, commande: str) -> Resultat:
        return self._ssh(edge, f"sudo sh -c {shlex.quote(commande)}", delai_s=30)

    def planifier_sur_edge(self, edge: str, delai_s: float, commande: str) -> Resultat:
        return self._ssh(edge, "sudo " + perturbations.planifier(commande, delai_s), delai_s=30)

    def commandes(self, code: str, edge: str, duree_s: float) -> perturbations.Commandes:
        return perturbations.commandes(code, self.cartes[edge], None, duree_s,
                                       "k3s ctr run -d --rm")

    def sql_csv(self, requete: str) -> str:
        return self._kubectl("exec", "deployment/postgres", "--", "psql", "-U", "vidp", "-d",
                             "vidp", "-c", requete).texte

    def _exec_edge(self, edge: str, code: str) -> Resultat:
        return self._kubectl("exec", f"deployment/{edge}", "-c", "edge", "--", "python", "-c",
                             code)

    def en_attente(self) -> dict[str, int]:
        sortie = {e: int(self._exec_edge(e, _ATTENTE_EDGE).texte.strip() or 0)
                  for e in self.edges}
        sortie["cloud"] = int(self.sql_csv(
            "COPY (SELECT count(*) FROM travaux WHERE etat IN ('en_attente','en_cours')) "
            "TO STDOUT").strip() or 0)
        return sortie

    def copie_buffer(self, edge: str) -> bytes:
        return self._exec_edge(edge, _COPIE_BUFFER).sortie

    def politique(self, edge: str) -> bytes:
        return self._kubectl("exec", f"deployment/{edge}", "-c", "edge", "--", "sh", "-c",
                             _POLITIQUE).sortie

    def verifier_segments(self) -> str:
        return self._kubectl("exec", "-i", "deployment/cloud-worker", "--", "python", "-",
                             entree=VERIFIER_SEGMENTS.read_bytes(), delai_s=1800).texte

    def configuration(self) -> dict[str, dict]:
        """Variables d'environnement de chaque conteneur, telles que déclarées (sans secret :
        les secrets sont des fichiers montés, D9)."""
        deps = json.loads(self._kubectl("get", "deployment", "-o", "json").texte)["items"]
        return {f"{d['metadata']['name']}/{c['name']}": c.get("env", [])
                for d in deps for c in d["spec"]["template"]["spec"]["containers"]}

    def machines(self) -> dict[str, dict]:
        return {m: json.loads(self._ok(m, _MACHINE).texte) for m in self.hotes}

    def empreintes_videos(self) -> dict[str, str]:
        sortie = {}
        for edge in self.edges:
            r = self._ok(edge, "sha256sum /var/lib/vidp/camera/videos/*.mp4 2>/dev/null || true")
            for ligne in r.texte.splitlines():
                if ligne.strip():
                    sortie[f"{edge}:{Path(ligne.split()[1]).name}"] = ligne.split()[0]
        return sortie


def _verifier_edges(edges: tuple[str, ...]) -> None:
    inconnus = [e for e in edges if e not in EDGES]
    if EDGE_MESURE not in edges or inconnus:
        raise ValueError(f"Edge de l'essai : {edges} ; « {EDGE_MESURE} » est obligatoire, "
                         f"les autres parmi {EDGES}")


def _port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _attendre_port(port: int, tunnel: subprocess.Popen, delai_s: float = 20) -> None:
    fin = time.monotonic() + delai_s
    while time.monotonic() < fin:
        if tunnel.poll() is not None:
            raise RuntimeError(f"tunnel SSH vers l'observation : {tunnel.stderr.read().decode()}")
        try:
            socket.create_connection(("127.0.0.1", port), 1).close()
            return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("tunnel SSH vers l'observation : pas de réponse")

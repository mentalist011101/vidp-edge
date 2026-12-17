"""Banc k3s (S2-6) : un passage par commande, ou toute la campagne, sans geste manuel (D10).

Méthode et règle : README.md de ce dossier (règle validée avant la mesure, adaptations à la
session de mesure validées le 2026-12-15). Ce script ne décide rien : il produit les données
brutes, que analyse.py confronte à la règle.

    python banc.py coupure --duree 120 --agent 0 --sortie results/P02-coupure-120s-agent-0
    python banc.py repos --sortie results/P01-repos
    python banc.py campagne --sortie results          # reprend là où elle s'est arrêtée
    python banc.py campagne --sortie /tmp/essai --rapide   # répétition courte, hors mesure

Prérequis (root) : docker, k3d, kubectl, clang, nft, tc, nsenter, ping. Le réseau de l'hôte
n'est jamais modifié : tc et nft agissent dans l'espace de noms réseau des nœuds k3d.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

ICI = Path(__file__).resolve().parent
CLUSTER = "banc"
SERVEUR = f"k3d-{CLUSTER}-server-0"
AGENTS = [f"k3d-{CLUSTER}-agent-0", f"k3d-{CLUSTER}-agent-1"]
K3S_IMAGE = "rancher/k3s:v1.35.11-k3s1"
K3D_TOOLS = "rancher/k3d-tools:5.3"
CA_PROXY = Path("/root/.ccr/ca-bundle.crt")  # proxy de la session (images seulement)
PORTS = {  # ports du plan de contrôle comptés (P4)
    "p6443": ("tcp", "6443"),
    "p10250": ("tcp", "10250"),
    "p8472": ("udp", "8472"),
    "p51820": ("udp", "51820-51821"),
}
CGROUP = Path("/sys/fs/cgroup")


@dataclass
class Durees:
    """Durées d'un passage, en secondes (README : P3, P4, P5 et précisions de méthode)."""

    chauffe_coupure: int = 300
    nominal: int = 120
    apres: int = 600
    chauffe_repos: int = 600
    mesure_trafic: int = 3600
    mesure_cout: int = 1800
    releve_pods: int = 10
    releve_compteurs: int = 60

    @classmethod
    def rapides(cls) -> Durees:
        """Répétition générale du script (hors mesure) : tout est raccourci."""
        return cls(30, 20, 60, 30, 120, 60, 10, 20)


def maintenant() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def lancer(cmd: list[str], check: bool = True, timeout: float = 600, **kw) -> str:
    # Liste d'arguments sans shell, outils de l'hôte (docker, k3d, kubectl, nft, tc).
    resultat = subprocess.run(  # noqa: S603
        cmd, capture_output=True, text=True, timeout=timeout, **kw)
    if check and resultat.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} → {resultat.returncode} : {resultat.stderr.strip()}")
    return resultat.stdout


def journal(sortie: Path, message: str) -> None:
    ligne = f"{maintenant()} {message}"
    print(ligne, flush=True)
    with open(sortie / "deroulement.log", "a") as f:
        f.write(ligne + "\n")


# --- Cluster ----------------------------------------------------------------------------------


def supprimer_cluster() -> None:
    lancer(["k3d", "cluster", "delete", CLUSTER], check=False, timeout=300)


def creer_cluster(sortie: Path) -> None:
    """1 serveur (Cloud), 2 agents (Edge) ; adaptations 2 et 3 du README ; pas de LB k3d."""
    supprimer_cluster()
    cmd = [
        "k3d", "cluster", "create", CLUSTER, "--servers", "1", "--agents", "2",
        "--image", K3S_IMAGE, "--no-lb", "--timeout", "300s",
        "--k3s-arg", "--kubelet-arg=fail-cgroupv1=false@all:*",
        "--k3s-arg", "--node-label=vidp/role=edge@agent:*",
        "-v", f"{ICI / 'containerd-oom.toml'}:"
              "/var/lib/rancher/k3s/agent/etc/containerd/config-v3.toml.d/oom.toml@all",
    ]
    if CA_PROXY.exists():
        cmd += ["-v", f"{CA_PROXY}:/etc/ssl/certs/ca-certificates.crt@all"]
    env = os.environ | {"K3D_IMAGE_TOOLS": K3D_TOOLS}
    lancer(cmd, timeout=420, env=env)
    lancer(["kubectl", "apply", "-f", str(ICI / "manifests" / "producteur.yaml")])
    cm = lancer(["kubectl", "create", "configmap", "producteur", "-n", "vidp-banc",
                 f"--from-file={ICI / 'producteur.py'}", "--dry-run=client", "-o", "yaml"])
    lancer(["kubectl", "apply", "-f", "-"], input=cm)
    modele = (ICI / "manifests" / "temoin.yaml").read_text()
    for agent in AGENTS:
        lancer(["kubectl", "apply", "-f", "-"], input=modele.replace("__AGENT__", agent))
    attendre_pret(sortie)


def attendre_pret(sortie: Path, delai: float = 600) -> None:
    """Images chargées et tous les pods prêts avant la chauffe (outillage, README)."""
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        pods = json.loads(lancer(["kubectl", "get", "pods", "-A", "-o", "json"], check=False)
                          or '{"items": []}')["items"]
        en_attente = [p["metadata"]["name"] for p in pods
                      if p["status"].get("phase") not in ("Running", "Succeeded")
                      or (p["status"].get("phase") == "Running"
                          and not all(c.get("ready")
                                      for c in p["status"].get("containerStatuses", [])))]
        nos_pods = [p for p in pods if p["metadata"]["namespace"] == "vidp-banc"]
        if not en_attente and len(nos_pods) == 4:
            journal(sortie, f"cluster prêt ({len(pods)} pods)")
            return
        time.sleep(5)
    raise RuntimeError(f"cluster pas prêt après {delai} s : {en_attente}")


def pid(conteneur: str) -> str:
    return lancer(["docker", "inspect", "-f", "{{.State.Pid}}", conteneur]).strip()


def ip(conteneur: str) -> str:
    return lancer(["docker", "inspect", "-f",
                   "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", conteneur]).strip()


def dans_noeud(conteneur: str, cmd: list[str], **kw) -> str:
    """Commande de l'hôte dans l'espace de noms réseau du nœud seulement (pas son cgroup)."""
    return lancer(["nsenter", "-t", pid(conteneur), "-n", *cmd], **kw)


# --- Coupure (adaptation 1) -------------------------------------------------------------------


def objet_coupure() -> Path:
    obj = Path(tempfile.gettempdir()) / "vidp-banc" / "coupure.o"
    obj.parent.mkdir(exist_ok=True)
    inclure = f"/usr/include/{platform.machine()}-linux-gnu"
    lancer(["clang", "-O2", "-g", "-target", "bpf", f"-I{inclure}", "-c",
            str(ICI / "coupure.c"), "-o", str(obj)])
    return obj


def couper(agent: str, obj: Path) -> None:
    dans_noeud(agent, ["tc", "qdisc", "add", "dev", "eth0", "clsact"])
    dans_noeud(agent, ["tc", "filter", "add", "dev", "eth0", "egress", "bpf", "da",
                       "obj", str(obj), "sec", "tc/egress"])
    dans_noeud(agent, ["tc", "filter", "add", "dev", "eth0", "ingress", "bpf", "da",
                       "obj", str(obj), "sec", "tc/ingress"])


def retablir(agent: str) -> None:
    dans_noeud(agent, ["tc", "qdisc", "del", "dev", "eth0", "clsact"], check=False)


def ping_recus(agent: str) -> int:
    sortie = dans_noeud(agent, ["ping", "-c", "3", "-W", "1", ip(SERVEUR)], check=False)
    for ligne in sortie.splitlines():
        if "received" in ligne:
            return int(ligne.split(",")[1].split()[0])
    return 0


# --- Relevés ----------------------------------------------------------------------------------


NFT_ENTETE = """
table inet vidp_banc {{
  {compteurs}
  chain entree {{ type filter hook input priority -400; policy accept;
    {entree}
  }}
  chain sortie {{ type filter hook output priority -400; policy accept;
    {sortie}
  }}
}}
"""


def installer_compteurs(agent: str) -> None:
    """Compteurs nftables par port de contrôle, sur eth0, dans les deux sens (P4)."""
    noms = ["tout_in", "tout_out"] + [f"{n}_{s}" for n in PORTS for s in ("in", "out")]
    entree = ['iifname "eth0" counter name tout_in']
    sortie = ['oifname "eth0" counter name tout_out']
    for nom, (proto, port) in PORTS.items():
        for regles, carte, sens in ((entree, "iifname", "in"), (sortie, "oifname", "out")):
            regles.append(f'{carte} "eth0" {proto} dport {port} counter name {nom}_{sens}')
            regles.append(f'{carte} "eth0" {proto} sport {port} {proto} dport != {port} '
                          f"counter name {nom}_{sens}")
    texte = NFT_ENTETE.format(compteurs="\n  ".join(f"counter {n} {{}}" for n in noms),
                              entree="\n    ".join(entree), sortie="\n    ".join(sortie))
    dans_noeud(agent, ["nft", "delete", "table", "inet", "vidp_banc"], check=False)
    dans_noeud(agent, ["nft", "-f", "-"], input=texte)


def lire_compteurs(agent: str) -> dict[str, int]:
    donnees = json.loads(dans_noeud(agent, ["nft", "-j", "list", "counters", "table", "inet",
                                            "vidp_banc"]))
    valeurs = {e["counter"]["name"]: e["counter"]["bytes"]
               for e in donnees["nftables"] if "counter" in e}
    valeurs["tout"] = valeurs.pop("tout_in", 0) + valeurs.pop("tout_out", 0)
    return valeurs


def cgroup_noeud(agent: str) -> dict[str, int]:
    """CPU (ns) et mémoire (octets) du conteneur du nœud et de son sous-groupe kubepods (v1)."""
    ident = lancer(["docker", "inspect", "-f", "{{.Id}}", agent]).strip()
    cpu, mem = CGROUP / "cpuacct" / "docker" / ident, CGROUP / "memory" / "docker" / ident

    def stat(dossier: Path) -> int:
        for ligne in (dossier / "memory.stat").read_text().splitlines():
            if ligne.startswith("total_rss "):
                return int(ligne.split()[1])
        return 0

    return {
        "cpu_ns": int((cpu / "cpuacct.usage").read_text()),
        "kubepods_cpu_ns": int((cpu / "kubepods" / "cpuacct.usage").read_text()),
        "mem": int((mem / "memory.usage_in_bytes").read_text()),
        "kubepods_mem": int((mem / "kubepods" / "memory.usage_in_bytes").read_text()),
        "rss": stat(mem),
        "kubepods_rss": stat(mem / "kubepods"),
    }


def reduire_pods(brut: dict) -> list[dict]:
    pods = []
    for p in brut["items"]:
        statuts = p["status"].get("containerStatuses", [])
        pods.append({
            "ns": p["metadata"]["namespace"],
            "name": p["metadata"]["name"],
            "uid": p["metadata"]["uid"],
            "app": p["metadata"].get("labels", {}).get("app"),
            "node": p["spec"].get("nodeName"),
            "phase": p["status"].get("phase"),
            "ready": all(c.get("ready") for c in statuts) if statuts else False,
            "restarts": sum(c.get("restartCount", 0) for c in statuts),
            "deleted": "deletionTimestamp" in p["metadata"],
        })
    return pods


def reduire_noeuds(brut: dict) -> list[dict]:
    noeuds = []
    for n in brut["items"]:
        pret = next((c["status"] for c in n["status"].get("conditions", [])
                     if c["type"] == "Ready"), None)
        noeuds.append({"name": n["metadata"]["name"], "ready": pret,
                       "taints": [t["key"] for t in n["spec"].get("taints", [])]})
    return noeuds


class Releveur:
    """Relevés périodiques en arrière-plan, écrits en JSON Lines dans le dossier du passage."""

    def __init__(self, sortie: Path, durees: Durees) -> None:
        self.sortie, self.durees = sortie, durees
        self.arret = threading.Event()
        self.cgroups_actif = threading.Event()
        self.fils: list[threading.Thread] = []

    def _boucle(self, periode: float, fonction) -> None:
        prochain = time.monotonic()
        while not self.arret.is_set():
            try:
                fonction()
            except Exception as e:  # un relevé manqué ne doit pas arrêter le passage
                journal(self.sortie, f"relevé en échec ({fonction.__name__}) : {e}")
            prochain += periode
            self.arret.wait(max(0.0, prochain - time.monotonic()))

    def _ecrire(self, fichier: str, donnees: dict) -> None:
        with open(self.sortie / fichier, "a") as f:
            f.write(json.dumps(donnees) + "\n")

    def pods(self) -> None:
        ts = maintenant()
        brut = lancer(["kubectl", "get", "pods", "-A", "-o", "json", "--request-timeout=8s"])
        self._ecrire("pods.jsonl", {"ts": ts, "pods": reduire_pods(json.loads(brut))})
        brut = lancer(["kubectl", "get", "nodes", "-o", "json", "--request-timeout=8s"])
        self._ecrire("nodes.jsonl", {"ts": ts, "nodes": reduire_noeuds(json.loads(brut))})

    def compteurs(self) -> None:
        self._ecrire("compteurs.jsonl",
                     {"ts": maintenant(), "noeuds": {a: lire_compteurs(a) for a in AGENTS}})

    def cgroups(self) -> None:
        if self.cgroups_actif.is_set():
            self._ecrire("cgroups.jsonl",
                         {"ts": maintenant(), "noeuds": {a: cgroup_noeud(a) for a in AGENTS}})

    def demarrer(self) -> None:
        for periode, fonction in ((self.durees.releve_pods, self.pods),
                                  (self.durees.releve_compteurs, self.compteurs),
                                  (1, self.cgroups)):
            fil = threading.Thread(target=self._boucle, args=(periode, fonction), daemon=True)
            fil.start()
            self.fils.append(fil)

    def arreter(self) -> None:
        self.arret.set()
        for fil in self.fils:
            fil.join(timeout=30)


# --- Collecte et configuration ----------------------------------------------------------------


def collecter(sortie: Path) -> None:
    """Après le passage : journaux et liste des segments de chaque nœud, événements, logs k3s."""
    for agent in AGENTS:
        with tempfile.TemporaryDirectory() as tmp:
            lancer(["docker", "cp", f"{agent}:/var/lib/vidp-banc", tmp], check=False)
            for role in ("edge", "temoin"):
                source, cible = Path(tmp) / "vidp-banc" / role, sortie / "noeuds" / agent / role
                cible.mkdir(parents=True, exist_ok=True)
                fichiers = {}
                if source.exists():
                    for f in source.glob("seg_*.bin"):
                        fichiers[f.name[4:10]] = f.stat().st_size
                    if (source / "journal.jsonl").exists():
                        shutil.copy(source / "journal.jsonl", cible / "journal.jsonl")
                (cible / "fichiers.json").write_text(json.dumps(dict(sorted(fichiers.items()))))
    evenements = json.loads(lancer(["kubectl", "get", "events", "-A", "-o", "json"], check=False)
                            or '{"items": []}')["items"]
    (sortie / "events.json").write_text(json.dumps([{
        "ts": e.get("lastTimestamp") or e.get("eventTime"), "ns": e["metadata"]["namespace"],
        "type": e.get("type"), "reason": e.get("reason"),
        "objet": f"{e['involvedObject'].get('kind')}/{e['involvedObject'].get('name')}",
        "message": e.get("message"), "count": e.get("count"),
    } for e in evenements], indent=1))
    for noeud in (SERVEUR, *AGENTS):
        logs = subprocess.run(  # noqa: S603
            ["docker", "logs", noeud], capture_output=True, timeout=120)  # noqa: S607
        with gzip.open(sortie / f"k3s-{noeud}.log.gz", "wb") as f:
            f.write(logs.stdout + logs.stderr)


def configuration(type_: str, durees: Durees) -> dict:
    racine = ICI.parents[1]
    sha = lancer(["git", "-C", str(racine), "rev-parse", "HEAD"], check=False).strip()
    sale = bool(lancer(["git", "-C", str(racine), "status", "--porcelain", "--", str(ICI),
                        f":!{ICI / 'results'}"], check=False).strip())
    memoire = next(ligne for ligne in Path("/proc/meminfo").read_text().splitlines()
                   if ligne.startswith("MemTotal"))
    return {
        "type": type_,
        "agents": AGENTS,
        "serveur": SERVEUR,
        "durees_s": durees.__dict__,
        "code": {"git": sha, "modifie": sale},
        "versions": {
            "k3s_image": K3S_IMAGE,
            "k3d": lancer(["k3d", "version"], check=False).strip(),
            "k3d_tools": K3D_TOOLS,
            "kubectl": lancer(["kubectl", "version", "--client"], check=False).strip(),
            "docker": lancer(["docker", "version", "-f", "{{.Server.Version}}"],
                             check=False).strip(),
            "noyau": platform.release(),
        },
        "machine": {"vcpu": os.cpu_count(), "memoire": memoire.split(":")[1].strip(),
                    "note": "session cloud de l'agent D (~4 vCPU, 16 Go), pas la VM du pire cas "
                            "(D12 : 2 vCPU, 4 Go) ; cgroup v1 ; adaptations du README"},
    }


def ecrire_config(sortie: Path, config: dict) -> None:
    (sortie / "config.json").write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n")


# --- Passages ---------------------------------------------------------------------------------


def passage_coupure(sortie: Path, duree: int, agent_idx: int, durees: Durees) -> dict:
    agent = AGENTS[agent_idx]
    config = configuration("coupure", durees) | {"duree_coupure_s": duree, "noeud_coupe": agent,
                                                  "verifications_ping": [], "valide": True}
    obj = objet_coupure()
    config["cree"] = maintenant()
    creer_cluster(sortie)
    for a in AGENTS:
        installer_compteurs(a)
    releveur = Releveur(sortie, durees)
    releveur.demarrer()
    try:
        journal(sortie, f"chauffe {durees.chauffe_coupure} s")
        time.sleep(durees.chauffe_coupure)
        config["debut"] = maintenant()
        journal(sortie, f"régime nominal {durees.nominal} s")
        time.sleep(durees.nominal)
        couper(agent, obj)
        config["coupure"] = maintenant()
        recus = ping_recus(agent)
        config["verifications_ping"].append({"ts": maintenant(), "attendu": 0, "recus": recus})
        journal(sortie, f"coupure de {agent} pendant {duree} s (ping : {recus}/3 reçus)")
        time.sleep(max(0, duree - 4))
        recus = ping_recus(agent)
        config["verifications_ping"].append({"ts": maintenant(), "attendu": 0, "recus": recus})
        retablir(agent)
        config["retablissement"] = maintenant()
        recus = 0
        for _ in range(10):
            recus = ping_recus(agent)
            if recus:
                break
        config["verifications_ping"].append({"ts": maintenant(), "attendu": ">0", "recus": recus})
        journal(sortie, f"rétablissement (ping : {recus}/3 reçus) ; observation {durees.apres} s")
        if any(v["attendu"] == 0 and v["recus"] for v in config["verifications_ping"]) or not recus:
            config["valide"] = False
            config["incident"] = "coupure ou rétablissement non vérifié par ping (P6)"
        time.sleep(durees.apres)
        config["fin"] = maintenant()
    finally:
        retablir(agent)
        releveur.arreter()
        ecrire_config(sortie, config)
    collecter(sortie)
    return config


def passage_repos(sortie: Path, durees: Durees) -> dict:
    config = configuration("repos", durees) | {"valide": True}
    config["cree"] = maintenant()
    creer_cluster(sortie)
    for a in AGENTS:
        installer_compteurs(a)
    releveur = Releveur(sortie, durees)
    releveur.demarrer()
    try:
        journal(sortie, f"chauffe {durees.chauffe_repos} s")
        time.sleep(durees.chauffe_repos)
        releveur.compteurs()  # point de départ exact du comptage
        config["debut"] = maintenant()
        releveur.cgroups_actif.set()
        journal(sortie, f"mesure : coût {durees.mesure_cout} s, trafic {durees.mesure_trafic} s")
        time.sleep(durees.mesure_cout)
        releveur.cgroups_actif.clear()
        config["fin_repos"] = maintenant()
        time.sleep(durees.mesure_trafic - durees.mesure_cout)
        releveur.compteurs()
        config["fin"] = maintenant()
    finally:
        releveur.arreter()
        ecrire_config(sortie, config)
    collecter(sortie)
    return config


def executer(sortie: Path, fonction, *args) -> dict:
    sortie.mkdir(parents=True, exist_ok=False)
    try:
        config = fonction(sortie, *args)
    except Exception as e:
        journal(sortie, f"passage interrompu : {e}")
        chemin = sortie / "config.json"
        config = json.loads(chemin.read_text()) if chemin.exists() else {}
        config |= {"valide": False, "incident": f"erreur du script : {e}"}
        ecrire_config(sortie, config)
    finally:
        supprimer_cluster()
    (sortie / "termine").write_text(maintenant() + "\n")
    journal(sortie, f"passage terminé, valide = {config.get('valide')}")
    return config


# Plan de la campagne (README, P2 et précisions de méthode) : repos et coupures alternés ;
# chaque durée de coupure touche les deux Edge.
PLAN = [
    ("P01", "repos", None, None),
    ("P02", "coupure", 120, 0), ("P03", "coupure", 900, 0),
    ("P04", "coupure", 120, 1), ("P05", "coupure", 900, 1),
    ("P06", "repos", None, None),
    ("P07", "coupure", 120, 0), ("P08", "coupure", 900, 0),
    ("P09", "coupure", 120, 1), ("P10", "coupure", 900, 1),
    ("P11", "repos", None, None),
    ("P12", "coupure", 120, 0), ("P13", "coupure", 900, 1),
]
ESSAIS_MAX = 3  # un passage invalide (P6) est refait, au plus deux fois


def nom_passage(ident: str, type_: str, duree: int | None, agent: int | None, essai: int) -> str:
    if type_ == "repos":
        return f"{ident}-repos-e{essai}"
    return f"{ident}-coupure-{duree}s-agent-{agent}-e{essai}"


def campagne(racine: Path, durees: Durees) -> None:
    racine.mkdir(parents=True, exist_ok=True)
    cahier = racine / "cahier.md"
    for ident, type_, duree, agent in PLAN:
        for essai in range(1, ESSAIS_MAX + 1):
            dossier = racine / nom_passage(ident, type_, duree, agent, essai)
            if (dossier / "termine").exists():
                config = json.loads((dossier / "config.json").read_text())
                if config.get("valide"):
                    break
                continue
            if dossier.exists():  # passage interrompu (machine redémarrée) : gardé, refait
                dossier.rename(dossier.with_name(f"{dossier.name}-interrompu-{int(time.time())}"))
                with open(cahier, "a") as f:
                    f.write(f"- {maintenant()} {dossier.name} : interrompu (machine redémarrée ?), "
                            "refait\n")
            if type_ == "repos":
                config = executer(dossier, passage_repos, durees)
            else:
                config = executer(dossier, passage_coupure, duree, agent, durees)
            with open(cahier, "a") as f:
                incident = config.get("incident", "")
                f.write(f"- {maintenant()} {dossier.name} : valide = {config.get('valide')} "
                        f"{incident}\n")
            if config.get("valide"):
                break
    (racine / "campagne-terminee").write_text(maintenant() + "\n")


def main() -> None:
    if os.geteuid() != 0:
        sys.exit("à lancer en root (tc, nft et nsenter dans les nœuds)")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sous = parser.add_subparsers(dest="commande", required=True)
    p = sous.add_parser("coupure")
    p.add_argument("--duree", type=int, required=True)
    p.add_argument("--agent", type=int, choices=(0, 1), required=True)
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--rapide", action="store_true")
    p = sous.add_parser("repos")
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--rapide", action="store_true")
    p = sous.add_parser("campagne")
    p.add_argument("--sortie", type=Path, required=True)
    p.add_argument("--rapide", action="store_true")
    args = parser.parse_args()
    durees = Durees.rapides() if args.rapide else Durees()
    if args.commande == "coupure":
        executer(args.sortie, passage_coupure, args.duree, args.agent, durees)
    elif args.commande == "repos":
        executer(args.sortie, passage_repos, durees)
    else:
        campagne(args.sortie, durees)


if __name__ == "__main__":
    main()

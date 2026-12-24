"""Déroulé d'un essai du test de charge du Cloud (T5, #221) sur le déploiement k3s, et ordre des
5 paires (docs/PROTOCOLE.md, « Test de charge du Cloud à deux flux »).

Un essai : remise à zéro du Cloud (procédure de la campagne) → services de l'Edge arrêtés →
injecteur dans un pod sur `edge-a`, image de l'Edge (chauffe 5 min, charge 20 min, envois en vol
5 min) → export du dossier → `TERMINE`, écrit en dernier.

Le corpus de chaque vidéo est d'abord enregistré une fois (`enregistrer`) depuis le buffer d'un
Edge qui a tourné en mode EF, puis déposé sur `edge-a` dans `CORPUS_VM/<flux>`.
"""

from __future__ import annotations

import json
import shlex
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from experiments.essai import plan
from experiments.essai.lancer import (
    Horloge,
    exporter_energie,
    exporter_loki,
    exporter_prometheus,
    iso,
    version,
)
from experiments.essai.pilote import TABLES, PiloteK3s, requete_copie

ICI = Path(__file__).resolve().parent
GRAINE = 202612233  # protocole, « Répétitions et ordre »
PAIRES = 5
CONFIGURATIONS = {"1F": ("C1",), "2F": ("C1", "C6")}
PHASES_S = {"chauffe": 300.0, "charge": 1200.0, "vol": 300.0}
EDGE = "edge-a"  # l'injecteur tourne sur la VM de l'Edge mesuré
CORPUS_VM = "/var/lib/vidp/charge/corpus"
RUNS_VM = "/var/lib/vidp/charge/runs"
POD = "charge-injecteur"
CODE = "charge-injecteur-code"
MARGE_POD_S = 900.0  # démarrage du pod, derniers envois, écriture du résumé
SONDAGE_S = 15.0
REMARQUE_ECHELLE = "durées raccourcies : vérification du script, pas une mesure"


@dataclass(frozen=True)
class Essai:
    configuration: str  # 1F ou 2F
    paire: int
    rang: int  # 1 ou 2 dans la paire
    phases_s: dict[str, float] = field(default_factory=lambda: dict(PHASES_S), compare=False)

    @property
    def flux(self) -> tuple[str, ...]:
        return CONFIGURATIONS[self.configuration]

    def plan(self) -> dict:
        return {"schema": 1, "test": "charge", "configuration": self.configuration,
                "paire": self.paire, "rang": self.rang, "flux": list(self.flux),
                "phases_s": self.phases_s, "graine": GRAINE, "mode": "EF",
                "variables": plan.MODES["EF"]}


def ordre() -> dict[int, list[str]]:
    """Ordre tiré dans chaque paire ; doit redonner le tableau du protocole (test)."""
    return plan.tirer(sorted(CONFIGURATIONS), GRAINE, PAIRES)


def campagne(echelle: float = 1.0) -> list[Essai]:
    phases = {k: v * echelle for k, v in PHASES_S.items()}
    return [Essai(c, paire, rang, dict(phases))
            for paire, confs in ordre().items() for rang, c in enumerate(confs, start=1)]


def nom_dossier(essai: Essai, t: float) -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t)) + (
        f"_charge-{essai.configuration}_p{essai.paire}")


def faits(runs: Path) -> set[tuple[str, int]]:
    """Essais valides déjà terminés (dossier avec `TERMINE` et sans `INVALIDE`) : une campagne
    reprise d'une session à l'autre ne les refait pas."""
    sortie = set()
    for d in runs.glob("*_charge-*_p*"):
        if (d / "TERMINE").exists() and not (d / "INVALIDE").exists():
            conf, paire = d.name.split("_charge-", 1)[1].split("_p")
            sortie.add((conf, int(paire)))
    return sortie


# --- Machines ---------------------------------------------------------------------------------


class Machines:
    """Ce que l'injecteur demande au déploiement, par le pilote k3s de la campagne."""

    def __init__(self, pilote: PiloteK3s) -> None:
        self.p = pilote

    def kubectl(self, *args: str, entree: bytes | None = None, delai_s: float = 600) -> str:
        return self.p._kubectl(*args, entree=entree, delai_s=delai_s).texte

    def sur(self, machine: str, commande: str, entree: bytes | None = None,
            delai_s: float = 600) -> bytes:
        return self.p._ok(machine, commande, entree, delai_s).sortie

    def deploiement(self, nom: str) -> dict:
        return json.loads(self.kubectl("get", "deployment", nom, "-o", "json"))

    def arreter_edges(self) -> None:
        """Services de l'Edge arrêtés (protocole) : déploiements des Edge à 0."""
        self.kubectl("scale", "deployment", *self.p.edges, "--replicas=0")
        commande = shlex.join(["wait", "--for=delete", "pod", "-l", "app=edge",
                               "--timeout=300s"])
        r = self.p._ssh("cloud", f"sudo k3s kubectl -n {self.p.espace} {commande}", delai_s=360)
        # Selon la version, « plus aucun pod » est une erreur de kubectl : c'est le but ici.
        if r.code != 0 and "no matching resources" not in r.erreur:
            raise RuntimeError(f"cloud : kubectl {commande} : {r.erreur.strip()[-500:]}")

    def volume_buffer(self, edge: str) -> str:
        """Dossier du volume `<edge>-buffer` sur la machine de l'Edge (local-path de k3s)."""
        pvc = json.loads(self.kubectl("get", "pvc", f"{edge}-buffer", "-o", "json"))
        pv = json.loads(self.kubectl("get", "pv", pvc["spec"]["volumeName"], "-o", "json"))
        spec = pv["spec"]
        return (spec.get("local") or spec.get("hostPath"))["path"]


def pod_injecteur(dep: dict, essai: Essai, sortie_vm: str, prefixe: str) -> dict:
    """Pod de l'injecteur, dérivé du déploiement de l'Edge : même image, même nœud, même nom
    du Cloud, même certificat, mêmes protections (D9)."""
    spec = dep["spec"]["template"]["spec"]
    edge_c = next(c for c in spec["containers"] if c["name"] == "edge")
    env = {e["name"]: e.get("value") for e in edge_c.get("env", [])}
    node = env["EDGE_NODE_ID"]
    ph = essai.phases_s
    commande = ["python", "/charge/code/injecteur.py", "--cloud-url", env["EDGE_CLOUD_URL"],
                "--node", node, "--prefixe", prefixe, "--sortie", "/charge/sortie",
                "--duree", f"{ph['chauffe'] + ph['charge']:g}", "--vol", f"{ph['vol']:g}"]
    for f in essai.flux:
        commande += ["--flux", f"{f}=/charge/corpus/{f}"]
    for option, variable in (("--tls-ca", "EDGE_TLS_CA"), ("--tls-cert", "EDGE_TLS_CERT"),
                             ("--tls-cle", "EDGE_TLS_CLE")):
        if env.get(variable):
            commande += [option, env[variable]]
    pki = next(v for v in spec["volumes"] if v["name"] == "pki")
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": POD, "labels": {"app": "charge"}},
        "spec": {
            "restartPolicy": "Never",
            "nodeSelector": spec["nodeSelector"],
            "hostAliases": spec.get("hostAliases", []),
            "enableServiceLinks": False,
            "securityContext": spec.get("securityContext", {}),
            "containers": [{
                "name": "injecteur", "image": edge_c["image"], "command": commande,
                "securityContext": edge_c.get("securityContext", {}),
                "env": [{"name": "PYTHONDONTWRITEBYTECODE", "value": "1"}],
                "volumeMounts": [
                    {"name": "pki", "mountPath": "/etc/vidp/pki", "readOnly": True},
                    {"name": "code", "mountPath": "/charge/code", "readOnly": True},
                    {"name": "corpus", "mountPath": "/charge/corpus", "readOnly": True},
                    {"name": "sortie", "mountPath": "/charge/sortie"}]}],
            "volumes": [
                pki,
                {"name": "code", "configMap": {"name": CODE}},
                {"name": "corpus", "hostPath": {"path": CORPUS_VM, "type": "Directory"}},
                {"name": "sortie", "hostPath": {"path": sortie_vm, "type": "Directory"}}],
        },
    }


def configmap_code() -> dict:
    return {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": CODE},
            "data": {n: (ICI / n).read_text() for n in ("injecteur.py", "corpus.py")}}


def utilisateur(dep: dict) -> int:
    """Utilisateur du conteneur de l'Edge : propriétaire du dossier de sortie sur la VM."""
    spec = dep["spec"]["template"]["spec"]
    edge_c = next(c for c in spec["containers"] if c["name"] == "edge")
    return int(edge_c.get("securityContext", {}).get("runAsUser")
               or spec.get("securityContext", {}).get("runAsUser") or 10001)


# --- Corpus ----------------------------------------------------------------------------------


def enregistrer(m: Machines, flux: str, source: str = EDGE, blocs: int = 10,
                video: str | None = None, premier_bloc: int = 0) -> dict:
    """Extrait le corpus `flux` du buffer de l'Edge `source` (qui a tourné en mode EF) et le
    dépose sur `edge-a`. Renvoie le résumé écrit par corpus.py."""
    buffer = m.volume_buffer(source)
    cible = f"{CORPUS_VM}/{flux}"
    args = [buffer, cible, "--blocs", str(blocs), "--premier-bloc", str(premier_bloc)]
    if video:
        args += ["--video", video]
    m.sur(source, f"sudo mkdir -p {CORPUS_VM}")
    sortie = m.sur(source, "sudo python3 - " + shlex.join(args),
                   entree=(ICI / "corpus.py").read_bytes())
    m.sur(source, f"sudo chmod -R a+rX {shlex.quote(CORPUS_VM)}")
    if source != EDGE:  # corpus enregistré sur un autre Edge (C6 sur edge-b, T4)
        archive = m.sur(source, f"sudo tar -C {shlex.quote(cible)} -cf - .", delai_s=1800)
        m.sur(EDGE, f"sudo mkdir -p {shlex.quote(cible)} && sudo tar -C {shlex.quote(cible)} "
                    f"-xf - && sudo chmod -R a+rX {shlex.quote(CORPUS_VM)}",
              entree=archive, delai_s=1800)
    return json.loads(sortie.decode().strip().splitlines()[-1])


# --- Un essai --------------------------------------------------------------------------------


def lancer(essai: Essai, pilote: PiloteK3s, runs: Path, echelle: float = 1.0,
           horloge: Horloge | None = None, machines: Machines | None = None) -> Path:
    horloge = horloge or Horloge()
    m = machines or Machines(pilote)
    t = horloge.maintenant()
    nom = nom_dossier(essai, t)
    dossier = runs / nom
    (dossier / "configuration").mkdir(parents=True)
    plan_json = essai.plan() | {"echelle": echelle, "pilote": pilote.nom}
    if echelle != 1.0:
        plan_json["remarque"] = REMARQUE_ECHELLE
    (dossier / "plan.json").write_text(json.dumps(plan_json, indent=1, ensure_ascii=False))
    (dossier / "version.json").write_text(json.dumps(version(), indent=1))
    invalide: list[str] = []
    notes: list[str] = []

    pilote.remise_a_zero(plan.MODES["EF"])
    m.arreter_edges()
    dep = m.deploiement(EDGE)
    sortie_vm = f"{RUNS_VM}/{nom}"
    m.sur(EDGE, f"sudo install -d -o {utilisateur(dep)} -m 0755 {shlex.quote(sortie_vm)}")
    m.kubectl("delete", "pod", POD, "--ignore-not-found", "--wait=true")
    m.kubectl("apply", "-f", "-", entree=json.dumps(configmap_code()).encode())
    prefixe = f"charge-{nom.split('_')[0]}-{essai.configuration}-p{essai.paire}"
    m.kubectl("apply", "-f", "-",
              entree=json.dumps(pod_injecteur(dep, essai, sortie_vm, prefixe)).encode())

    ph = essai.phases_s
    limite = horloge.maintenant() + ph["chauffe"] + ph["charge"] + ph["vol"] + MARGE_POD_S
    phase = ""
    while horloge.maintenant() < limite:
        phase = m.kubectl("get", "pod", POD, "-o", "jsonpath={.status.phase}").strip()
        if phase in ("Succeeded", "Failed"):
            break
        horloge.dormir(SONDAGE_S)
    (dossier / "injecteur").mkdir()
    (dossier / "injecteur" / "pod.log").write_text(
        m.kubectl("logs", POD, "--tail=-1") if phase else "")
    if phase != "Succeeded":
        invalide.append(f"injecteur : pod {phase or 'introuvable'} à la fin de l'attente")
    for fichier in ("injecteur.json", "injecteur.jsonl", "injecteur.csv"):
        try:
            contenu = m.sur(EDGE, f"sudo cat {shlex.quote(sortie_vm + '/' + fichier)}")
        except RuntimeError as e:
            invalide.append(f"{fichier} absent : {e}")
            continue
        # Le CSV est lu par l'analyseur à la racine du dossier (#247).
        cible = dossier / fichier if fichier.endswith(".csv") else dossier / "injecteur" / fichier
        cible.write_bytes(contenu)
    m.kubectl("delete", "pod", POD, "--ignore-not-found", "--wait=false")

    resume_chemin = dossier / "injecteur" / "injecteur.json"
    phases: dict[str, tuple[float, float]] = {}
    if resume_chemin.exists():
        resume = json.loads(resume_chemin.read_text())
        invalide += [f"injecteur : {r}" for r in resume.get("invalide", [])]
        t0 = _epoque(resume["t0"])
        bornes = [t0, t0 + ph["chauffe"], t0 + ph["chauffe"] + ph["charge"],
                  _epoque(resume["fin"])]
        phases = {"chauffe": (bornes[0], bornes[1]), "charge": (bornes[1], bornes[2]),
                  "vol": (bornes[2], bornes[3])}
        for f in essai.flux:  # empreintes du contenu rejoué (protocole, « Dossier »)
            (dossier / "corpus").mkdir(exist_ok=True)
            (dossier / "corpus" / f"{f}.json").write_bytes(
                m.sur(EDGE, f"sudo cat {CORPUS_VM}/{f}/corpus.json"))

    exporter(dossier, pilote, m, phases, invalide, notes)
    (dossier / "phases.json").write_text(json.dumps(
        {"schema": 1, "phases": {n: [iso(a), iso(b)] for n, (a, b) in phases.items()},
         "notes": notes}, indent=1, ensure_ascii=False))
    if invalide:
        (dossier / "INVALIDE").write_text("\n".join(invalide) + "\n")
    (dossier / "TERMINE").write_text(iso(horloge.maintenant()) + "\n")
    return dossier


def _epoque(texte: str) -> float:
    return datetime.fromisoformat(texte.replace("Z", "+00:00")).timestamp()


def exporter(dossier: Path, pilote: PiloteK3s, m: Machines,
             phases: dict[str, tuple[float, float]], invalide: list[str],
             notes: list[str]) -> None:
    """Fichiers du point 10 qui ont un sens ici : tables du Cloud, configuration, machines,
    métriques, journaux, énergie. Pas de buffer d'Edge : ses services sont arrêtés."""
    (dossier / "cloud").mkdir(exist_ok=True)
    for table in TABLES:
        (dossier / "cloud" / f"{table}.csv").write_text(pilote.sql_csv(requete_copie(table)))
    (dossier / "configuration" / "services.json").write_text(
        json.dumps(pilote.configuration(), indent=1, ensure_ascii=False))
    (dossier / "machines.json").write_text(json.dumps(pilote.machines(), indent=1))
    if not phases:
        notes.append("observation non exportée : phases inconnues (pas de résumé)")
        return
    debut, fin = phases["chauffe"][0], phases["vol"][1]
    try:
        with pilote.observation() as (prometheus, loki):
            invalide += [f"export Prometheus : {e}"
                         for e in exporter_prometheus(prometheus, debut, fin, dossier)]
            invalide += horloge_hors_tolerance(dossier, *phases["charge"])
            for nom, fonction, url in (("énergie", exporter_energie, prometheus),
                                       ("journaux", exporter_loki, loki)):
                if not url:
                    notes.append(f"{nom} : non exporté (pas d'adresse)")
                    continue
                try:
                    fonction(url, debut, fin, dossier)
                except (OSError, KeyError, ValueError) as e:
                    invalide.append(f"export {nom} : {e}")
    except RuntimeError as e:
        invalide.append(f"accès à l'observation : {e}")


def horloge_hors_tolerance(dossier: Path, debut: float, fin: float) -> list[str]:
    """Point 9 : incertitude d'horloge Edge–Cloud > 0,1 s pendant la charge mesurée."""
    chemin = dossier / "metriques" / "incertitude_horloge.json"
    if not chemin.exists():
        return ["incertitude d'horloge non exportée"]
    raisons = []
    for s in json.loads(chemin.read_text()).get("data", {}).get("result", []):
        valeurs = [float(v) for t, v in s["values"] if debut <= float(t) < fin]
        if valeurs and max(valeurs) > 0.1:
            raisons.append(f"incertitude d'horloge {s['metric'].get('node')} = "
                           f"{max(valeurs):.3f} s > 0,1 s")
    return raisons


def executer_campagne(pilote: PiloteK3s, runs: Path, echelle: float = 1.0,
                      lancer_un: Callable[[Essai], Path] | None = None) -> list[Path]:
    """Les 10 essais dans l'ordre tiré, sauf ceux déjà faits. Un essai invalide est relancé
    après sa paire ; invalide deux fois, la campagne s'arrête pour examen (comme le point 13)."""
    lancer_un = lancer_un or (lambda e: lancer(e, pilote, runs, echelle))
    deja = faits(runs)
    dossiers = []
    essais = campagne(echelle)
    for paire in range(1, PAIRES + 1):
        a_refaire = []
        for e in (e for e in essais if e.paire == paire):
            if (e.configuration, e.paire) in deja:
                continue
            d = lancer_un(e)
            dossiers.append(d)
            if (d / "INVALIDE").exists():
                a_refaire.append(e)
        for e in a_refaire:
            d = lancer_un(e)
            dossiers.append(d)
            if (d / "INVALIDE").exists():
                raise RuntimeError(f"essai {e.configuration} de la paire {e.paire} invalide deux"
                                   f" fois : campagne arrêtée pour examen ({d})")
    return dossiers


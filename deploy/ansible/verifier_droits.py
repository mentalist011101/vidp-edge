#!/usr/bin/env python3
"""Droits réels des conteneurs de VidP-Edge sur un nœud k3s (D9, S5-2).

    sudo python3 deploy/ansible/verifier_droits.py --requis edge,camera,ebpf,fluent-bit

Lancé sur chaque nœud k3s (Cloud et Edge), sous root, avec la bibliothèque standard seulement.
Pour chaque conteneur qui tourne dans l'espace de noms, il lit l'état du processus principal
vu par le noyau, et non la configuration demandée :

- son pid, par `k3s crictl inspect` ;
- `/proc/<pid>/status` : uid effectif, capacités effectives, `NoNewPrivs`, mode seccomp ;
- `/proc/<pid>/mountinfo` : la racine du conteneur est-elle montée en lecture seule ?

Règle (D9) : uid non nul, aucune capacité, racine en lecture seule, `no_new_privs`, filtre
seccomp. Deux exceptions, écrites ici et nulle part ailleurs :
- `fluent-bit` : root sans aucune capacité, pour lire les journaux des pods (fichiers de root) ;
- `ebpf` : root avec seulement CAP_BPF et CAP_PERFMON (bpftrace).

Affiche un tableau Markdown et rend 1 si un conteneur n'est pas conforme ou si aucun ne tourne.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

# Numéros des capacités Linux (linux/capability.h), pour nommer les bits de CapEff.
CAPACITES = (
    "CHOWN", "DAC_OVERRIDE", "DAC_READ_SEARCH", "FOWNER", "FSETID", "KILL", "SETGID", "SETUID",
    "SETPCAP", "LINUX_IMMUTABLE", "NET_BIND_SERVICE", "NET_BROADCAST", "NET_ADMIN", "NET_RAW",
    "IPC_LOCK", "IPC_OWNER", "SYS_MODULE", "SYS_RAWIO", "SYS_CHROOT", "SYS_PTRACE", "SYS_PACCT",
    "SYS_ADMIN", "SYS_BOOT", "SYS_NICE", "SYS_RESOURCE", "SYS_TIME", "SYS_TTY_CONFIG", "MKNOD",
    "LEASE", "AUDIT_WRITE", "AUDIT_CONTROL", "SETFCAP", "MAC_OVERRIDE", "MAC_ADMIN", "SYSLOG",
    "WAKE_ALARM", "BLOCK_SUSPEND", "AUDIT_READ", "PERFMON", "BPF", "CHECKPOINT_RESTORE",
)


@dataclass(frozen=True)
class Attendu:
    root: bool = False
    capacites: frozenset[str] = frozenset()
    raison: str = ""


ATTENDUS = {
    "fluent-bit": Attendu(root=True, raison="lit les journaux des pods, fichiers de root"),
    "ebpf": Attendu(root=True, capacites=frozenset({"BPF", "PERFMON"}),
                    raison="bpftrace : charger les programmes, s'attacher aux tracepoints"),
}

Executeur = Callable[[Sequence[str]], str]


@dataclass
class Etat:
    pod: str
    conteneur: str
    uid: int | None = None
    capacites: frozenset[str] = frozenset()
    lecture_seule: bool = False
    no_new_privs: bool = False
    seccomp: bool = False
    ecarts: list[str] = field(default_factory=list)


def executer(commande: Sequence[str]) -> str:
    return subprocess.run(commande, check=True, capture_output=True, text=True).stdout  # noqa: S603


def capacites(masque: int) -> frozenset[str]:
    return frozenset(nom for bit, nom in enumerate(CAPACITES) if masque >> bit & 1) | frozenset(
        f"bit{bit}" for bit in range(len(CAPACITES), 64) if masque >> bit & 1)


def lire_processus(pid: int, proc: Path) -> dict[str, str]:
    champs = {}
    for ligne in (proc / str(pid) / "status").read_text(encoding="utf-8").splitlines():
        cle, _, valeur = ligne.partition(":")
        champs[cle] = valeur.strip()
    return champs


def racine_en_lecture_seule(pid: int, proc: Path) -> bool:
    """Le dernier montage sur « / » vu par le processus est-il en lecture seule ?"""
    options = None
    for ligne in (proc / str(pid) / "mountinfo").read_text(encoding="utf-8").splitlines():
        morceaux = ligne.split()
        if len(morceaux) > 5 and morceaux[4] == "/":
            options = morceaux[5].split(",")
    return options is not None and "ro" in options


def etat(pod: str, conteneur: str, pid: int, proc: Path) -> Etat:
    statut = lire_processus(pid, proc)
    resultat = Etat(
        pod=pod, conteneur=conteneur,
        uid=int(statut["Uid"].split()[1]),   # réel, effectif, sauvé, système de fichiers
        capacites=capacites(int(statut["CapEff"], 16)),
        lecture_seule=racine_en_lecture_seule(pid, proc),
        no_new_privs=statut.get("NoNewPrivs") == "1",
        seccomp=statut.get("Seccomp") == "2")   # 2 : filtre actif
    attendu = ATTENDUS.get(conteneur, Attendu())
    if resultat.uid == 0 and not attendu.root:
        resultat.ecarts.append("root")
    if resultat.capacites != attendu.capacites:
        resultat.ecarts.append(f"capacités {sorted(resultat.capacites) or 'aucune'}")
    if not resultat.lecture_seule:
        resultat.ecarts.append("racine en écriture")
    if not resultat.no_new_privs:
        resultat.ecarts.append("no_new_privs absent")
    if not resultat.seccomp:
        resultat.ecarts.append("seccomp absent")
    return resultat


def conteneurs(crictl: Sequence[str], espace: str,
               executeur: Executeur) -> list[tuple[str, str, int]]:
    """(pod, conteneur, pid) des conteneurs qui tournent dans l'espace de noms."""
    liste = json.loads(executeur([*crictl, "ps", "--state", "Running", "-o", "json"]))
    trouves = []
    for c in liste.get("containers", []):
        etiquettes = c.get("labels", {})
        if etiquettes.get("io.kubernetes.pod.namespace") != espace:
            continue
        info = json.loads(executeur([*crictl, "inspect", c["id"]])).get("info", {})
        trouves.append((etiquettes.get("io.kubernetes.pod.name", "?"),
                        etiquettes.get("io.kubernetes.container.name", c["metadata"]["name"]),
                        int(info["pid"])))
    return sorted(trouves)


def tableau(etats: Sequence[Etat]) -> str:
    lignes = ["| Pod | Conteneur | uid | Capacités | Racine en lecture seule | no_new_privs "
              "| seccomp | Résultat |", "|---|---|---|---|---|---|---|---|"]
    for e in etats:
        attendu = ATTENDUS.get(e.conteneur)
        resultat = "; ".join(e.ecarts) if e.ecarts else (
            f"conforme (exception : {attendu.raison})" if attendu else "conforme")
        lignes.append(
            f"| `{e.pod}` | `{e.conteneur}` | {e.uid}"
            f" | {', '.join(sorted(e.capacites)) or 'aucune'}"
            f" | {'oui' if e.lecture_seule else 'non'} | {'oui' if e.no_new_privs else 'non'}"
            f" | {'filtre' if e.seccomp else 'non'} | {resultat} |")
    return "\n".join(lignes)


def main(arguments: Sequence[str] | None = None, executeur: Executeur = executer,
         proc: Path = Path("/proc")) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    analyse.add_argument("--espace", default="vidp", help="espace de noms Kubernetes")
    analyse.add_argument("--crictl", default="k3s crictl")
    analyse.add_argument("--requis", default="",
                         help="conteneurs qui doivent tourner ici, séparés par des virgules")
    options = analyse.parse_args(arguments)
    trouves = conteneurs(shlex.split(options.crictl), options.espace, executeur)
    if not trouves:
        print(f"aucun conteneur en marche dans l'espace de noms {options.espace}", file=sys.stderr)
        return 1
    etats = [etat(pod, nom, pid, proc) for pod, nom, pid in trouves]
    print(tableau(etats))
    # Un conteneur qui redémarre en boucle n'est pas « en marche » : sans cette liste, il
    # échapperait au contrôle.
    absents = sorted({n for n in options.requis.split(",") if n} - {e.conteneur for e in etats})
    if absents:
        print(f"conteneurs absents ou arrêtés : {', '.join(absents)}", file=sys.stderr)
    return 1 if absents or any(e.ecarts for e in etats) else 0


if __name__ == "__main__":
    sys.exit(main())

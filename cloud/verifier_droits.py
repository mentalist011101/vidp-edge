"""Vérifie les droits réels des conteneurs du Cloud qui tournent (D9, S5-2).

    uv run python -m cloud.verifier_droits                      # projet Compose « vidp-edge »
    uv run python -m cloud.verifier_droits -p vidp postgres cloud cloud-worker

Lancé depuis le poste, à côté de `docker compose … up`. Pour chaque service, deux sources :

- la configuration du conteneur (`docker inspect`) : utilisateur, lecture seule, capacités
  retirées, `no-new-privileges`, limite de processus, dossiers en écriture ;
- l'état vu de l'intérieur (`docker exec`) : uid par défaut du conteneur (celui d'un
  `docker exec`), uid effectif, capacités effectives et limites du processus 1
  (`/proc/1/status`), un essai d'écriture à la racine, qui doit échouer, et un contrôle que
  chaque volume en écriture l'est vraiment pour l'utilisateur du conteneur.

Affiche un tableau Markdown (à recopier dans `cloud/README.md`) et rend 1 si un contrôle échoue.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

SERVICES = ("postgres", "cloud", "cloud-worker")

# Lu dans le conteneur : uid, état du processus 1, puis essai d'écriture à la racine.
SONDE = ('id -u; grep -E "^(Uid|CapEff|CapBnd|NoNewPrivs):" /proc/1/status; '
         'if touch /.essai-ecriture 2>/dev/null; then rm -f /.essai-ecriture; echo ECRIT; '
         'else echo REFUSE; fi; '
         # Volumes passés en arguments : inscriptibles par l'utilisateur du conteneur ?
         'for d in "$@"; do [ -w "$d" ] || echo "NONINSCRIPTIBLE $d"; done')


@dataclass
class Droits:
    """Droits d'un conteneur et contrôles en échec."""

    service: str
    uid: int | None = None  # utilisateur par défaut du conteneur (docker exec)
    uid_pid1: int | None = None  # uid effectif du processus principal
    utilisateur: str = ""
    lecture_seule: bool = False
    ecriture_refusee: bool = False
    cap_eff: int | None = None
    cap_bnd: int | None = None
    no_new_privs: bool = False
    privilegie: bool = False
    pids_limit: int | None = None
    ecriture: list[str] = field(default_factory=list)
    non_inscriptibles: list[str] = field(default_factory=list)
    echecs: list[str] = field(default_factory=list)


def lire_sonde(sortie: str) -> dict[str, Any]:
    """Résultat de SONDE : uid, uid du processus 1, CapEff, CapBnd, NoNewPrivs, écriture."""
    lignes = [lg.strip() for lg in sortie.strip().splitlines() if lg.strip()]
    if not lignes:
        raise ValueError("sonde vide")
    etat: dict[str, Any] = {"uid": int(lignes[0]), "ecriture_refusee": "REFUSE" in lignes,
                            "non_inscriptibles": [lg.split(" ", 1)[1] for lg in lignes
                                                  if lg.startswith("NONINSCRIPTIBLE ")]}
    for lg in lignes[1:]:
        cle, _, valeur = lg.partition(":")
        if cle == "Uid":  # réel, effectif, sauvegardé, système de fichiers
            etat["uid_pid1"] = int(valeur.split()[1])
        elif cle == "CapEff":
            etat["cap_eff"] = int(valeur.strip(), 16)
        elif cle == "CapBnd":
            etat["cap_bnd"] = int(valeur.strip(), 16)
        elif cle == "NoNewPrivs":
            etat["no_new_privs"] = valeur.strip() == "1"
    return etat


def volumes_en_ecriture(inspect: dict[str, Any]) -> list[str]:
    """Volumes et montages en écriture (hors tmpfs), triés."""
    return sorted(m["Destination"] for m in inspect.get("Mounts") or [] if m.get("RW"))


def dossiers_en_ecriture(inspect: dict[str, Any]) -> list[str]:
    """Volumes et montages en écriture, puis tmpfs (en mémoire), triés."""
    montages = volumes_en_ecriture(inspect)
    tmpfs = [f"{d} (tmpfs)" for d in (inspect.get("HostConfig", {}).get("Tmpfs") or {})]
    return sorted(montages) + sorted(tmpfs)


def evaluer(service: str, inspect: dict[str, Any], sonde: dict[str, Any]) -> Droits:
    """Contrôles de D9 : non-root, racine en lecture seule, aucune capacité, pas d'élévation."""
    hote = inspect.get("HostConfig", {})
    d = Droits(
        service=service,
        uid=sonde.get("uid"),
        uid_pid1=sonde.get("uid_pid1"),
        utilisateur=inspect.get("Config", {}).get("User", ""),
        lecture_seule=bool(hote.get("ReadonlyRootfs")),
        ecriture_refusee=bool(sonde.get("ecriture_refusee")),
        cap_eff=sonde.get("cap_eff"),
        cap_bnd=sonde.get("cap_bnd"),
        no_new_privs=bool(sonde.get("no_new_privs")),
        privilegie=bool(hote.get("Privileged")),
        pids_limit=hote.get("PidsLimit") or None,
        ecriture=dossiers_en_ecriture(inspect),
        non_inscriptibles=list(sonde.get("non_inscriptibles", [])),
    )
    if d.uid in (None, 0) or d.uid_pid1 in (None, 0):
        d.echecs.append("processus root")
    if not d.lecture_seule or not d.ecriture_refusee:
        d.echecs.append("racine accessible en écriture")
    if d.cap_eff != 0 or d.cap_bnd != 0:
        d.echecs.append("capacités non retirées")
    if not d.no_new_privs:
        d.echecs.append("élévation de privilèges possible")
    if d.privilegie:
        d.echecs.append("conteneur privilégié")
    if d.non_inscriptibles:
        d.echecs.append("volume non inscriptible : " + ", ".join(d.non_inscriptibles))
    return d


def config_durcie(service: dict[str, Any]) -> list[str]:
    """Écarts au durcissement de D9 dans la configuration Compose d'un service (contrôle
    statique, sans Docker) : lecture seule, toutes capacités retirées, pas d'élévation,
    limite de processus, pas de mode privilégié, pas d'utilisateur root imposé."""
    ecarts = []
    if service.get("read_only") is not True:
        ecarts.append("read_only absent")
    if "ALL" not in (service.get("cap_drop") or []):
        ecarts.append("cap_drop ALL absent")
    if service.get("cap_add"):
        ecarts.append(f"cap_add {service['cap_add']}")
    if not any(str(o).replace("=", ":") in ("no-new-privileges:true", "no-new-privileges")
               for o in service.get("security_opt") or []):
        ecarts.append("no-new-privileges absent")
    if not service.get("pids_limit"):
        ecarts.append("pids_limit absent")
    if service.get("privileged"):
        ecarts.append("privileged")
    if str(service.get("user", "")).split(":")[0] in ("0", "root"):
        ecarts.append("user root")
    return ecarts


def tableau(droits: Sequence[Droits]) -> str:
    """Tableau Markdown des droits vérifiés."""
    def oui(x: bool) -> str:
        return "oui" if x else "**non**"

    lignes = [
        "| Service | uid (utilisateur) | Racine en lecture seule | Capacités | "
        "no-new-privileges | Processus max | En écriture | Résultat |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for d in droits:
        if d.uid is None:  # conteneur absent ou non sondé
            lignes.append(f"| `{d.service}` | — | — | — | — | — | — | **{', '.join(d.echecs)}** |")
            continue
        capacites = "aucune" if d.cap_eff == 0 and d.cap_bnd == 0 else (
            f"**effectives {d.cap_eff:#x}, limite {d.cap_bnd:#x}**"
            if d.cap_eff is not None and d.cap_bnd is not None else "**inconnues**")
        lignes.append(
            f"| `{d.service}` | {d.uid} ({d.utilisateur or 'image'})"
            f"{'' if d.uid_pid1 == d.uid else f', processus 1 : {d.uid_pid1}'} "
            f"| {oui(d.lecture_seule and d.ecriture_refusee)} | {capacites} "
            f"| {oui(d.no_new_privs)} | {d.pids_limit or '**illimité**'} "
            f"| {', '.join(f'`{e}`' for e in d.ecriture) or 'rien'} "
            f"| {'conforme' if not d.echecs else '**' + ', '.join(d.echecs) + '**'} |")
    return "\n".join(lignes)


def _docker(*args: str) -> str:
    # Outil du poste : docker trouvé dans le PATH, arguments fixés par ce module.
    return subprocess.run(["docker", *args], check=True, capture_output=True,  # noqa: S603, S607
                          text=True).stdout


def verifier(projet: str, services: Sequence[str]) -> list[Droits]:
    """Inspecte et sonde chaque service du projet Compose ; un service absent est un échec."""
    resultats = []
    for service in services:
        ident = _docker("compose", "-p", projet, "ps", "-q", service).strip().splitlines()
        if not ident:
            resultats.append(Droits(service=service, echecs=["conteneur absent"]))
            continue
        inspect = json.loads(_docker("inspect", ident[0]))[0]
        sonde = lire_sonde(_docker("exec", ident[0], "sh", "-c", SONDE, "sonde",
                                   *volumes_en_ecriture(inspect)))
        resultats.append(evaluer(service, inspect, sonde))
    return resultats


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-p", "--projet", default="vidp-edge",
                        help="nom du projet Compose (défaut : vidp-edge)")
    parser.add_argument("services", nargs="*", default=list(SERVICES))
    args = parser.parse_args(argv)
    droits = verifier(args.projet, args.services)
    print(tableau(droits))
    return 1 if any(d.echecs for d in droits) else 0


if __name__ == "__main__":
    sys.exit(main())

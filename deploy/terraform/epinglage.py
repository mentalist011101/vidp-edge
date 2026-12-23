#!/usr/bin/env python3
"""Épinglage des VM mesurées sur les cœurs de l'hôte (T3, PROTOCOLE.md point 1).

Lit la topologie de l'hôte (`lscpu -p=CPU,CORE,SOCKET`). S'il y a exactement deux cœurs physiques
à deux fils chacun (cas attendu d'un Codespace de 4 cœurs), la première VM reçoit les deux fils
d'un cœur et la seconde ceux de l'autre ; les autres VM et l'hôte restent libres. Sinon, aucune VM
n'est épinglée et la raison est donnée : la limite est déclarée dans le rapport.

Écrit un fichier de variables Terraform (`{"epinglage": {...}}`) et affiche sur la sortie standard
un résumé JSON (topologie, épinglage, raison), recopié dans `session.json` par le script d'essai.

    lscpu -p=CPU,CORE,SOCKET | python3 epinglage.py --sortie epinglage.auto.tfvars.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

MACHINES_MESUREES = ("edge-a", "cloud")


def coeurs(lscpu: str) -> dict[tuple[int, int], list[int]]:
    """Fils logiques par cœur physique (socket, cœur), d'après `lscpu -p=CPU,CORE,SOCKET`."""
    par_coeur: dict[tuple[int, int], list[int]] = defaultdict(list)
    for ligne in lscpu.splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#"):
            continue
        cpu, coeur, socket = (int(x) for x in ligne.split(",")[:3])
        par_coeur[(socket, coeur)].append(cpu)
    return {c: sorted(f) for c, f in sorted(par_coeur.items())}


def epingler(lscpu: str, machines: tuple[str, ...] = MACHINES_MESUREES) -> dict:
    """Épinglage proposé : `{"epinglage": {machine: "cpuset"}, "raison": ..., "topologie": ...}`."""
    topologie = coeurs(lscpu)
    resume = {"topologie": [{"socket": s, "coeur": c, "fils": f}
                            for (s, c), f in topologie.items()]}
    fils = [len(f) for f in topologie.values()]
    if len(machines) != 2:
        raison = "épinglage prévu pour deux VM mesurées exactement"
    elif len(topologie) != 2 or fils != [2, 2]:
        raison = (f"topologie de {len(topologie)} cœur(s) physique(s) à {fils} fils : "
                  "épinglage prévu seulement pour 2 cœurs de 2 fils (PROTOCOLE.md point 1)")
    else:
        groupes = list(topologie.values())
        epinglage = {m: ",".join(str(c) for c in g) for m, g in zip(machines, groupes, strict=True)}
        return {**resume, "epinglage": epinglage, "raison": None}
    return {**resume, "epinglage": {}, "raison": raison}


def main(argv: list[str] | None = None) -> int:
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("--sortie", type=Path, required=True,
                         help="fichier de variables Terraform à écrire (*.auto.tfvars.json)")
    parseur.add_argument("--machines", nargs="+", default=list(MACHINES_MESUREES))
    args = parseur.parse_args(argv)
    resultat = epingler(sys.stdin.read(), tuple(args.machines))
    args.sortie.write_text(json.dumps({"epinglage": resultat["epinglage"]}, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps(resultat, ensure_ascii=False, indent=2))
    if resultat["raison"]:
        print(f"aucun épinglage : {resultat['raison']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

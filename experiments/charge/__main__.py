"""python -m experiments.charge : test de charge du Cloud à deux flux (T5, #221).

    enregistrer  extraire le corpus d'un flux du buffer d'un Edge (une fois par vidéo)
    lancer       un essai (1F ou 2F, une paire)
    campagne     les 10 essais dans l'ordre tiré, reprise là où elle en est
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from experiments.charge import lancer as charge
from experiments.essai.__main__ import pilote_depuis
from experiments.essai.lancer import RACINE


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m experiments.charge", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True,
                        help="machines et adresses, comme pour la campagne (k3s.exemple.json)")
    parser.add_argument("--runs", type=Path, default=RACINE / "experiments" / "runs")
    parser.add_argument("--echelle", type=float, default=1.0,
                        help="< 1 : durées raccourcies (vérification, jamais une mesure)")
    sous = parser.add_subparsers(dest="commande", required=True)
    e = sous.add_parser("enregistrer", help="corpus d'un flux, depuis le buffer d'un Edge")
    e.add_argument("--flux", required=True, choices=("C1", "C6"))
    e.add_argument("--source", default=charge.EDGE,
                   help="Edge dont on lit le buffer (edge-b pour C6 enregistrée en T4)")
    e.add_argument("--blocs", type=int, default=10, help="blocs de 30 s (défaut 10, 5 min)")
    e.add_argument("--video", help="identifiant de la vidéo (défaut : la première du buffer)")
    e.add_argument("--premier-bloc", type=int, default=0)
    un = sous.add_parser("lancer", help="un essai")
    un.add_argument("--configuration", choices=sorted(charge.CONFIGURATIONS), required=True)
    un.add_argument("--paire", type=int, default=1)
    un.add_argument("--rang", type=int, default=1)
    sous.add_parser("campagne", help="les 5 paires, dans l'ordre tiré du protocole")
    args = parser.parse_args(argv)

    args.pilote, args.deux_edges = "k3s", False
    pilote = pilote_depuis(args)
    if args.commande == "enregistrer":
        sortie = charge.enregistrer(charge.Machines(pilote), args.flux, args.source, args.blocs,
                                    args.video, args.premier_bloc)
        print(json.dumps(sortie, ensure_ascii=False))
        return 0
    args.runs.mkdir(parents=True, exist_ok=True)
    if args.commande == "lancer":
        phases = {k: v * args.echelle for k, v in charge.PHASES_S.items()}
        essai = charge.Essai(args.configuration, args.paire, args.rang, phases)
        print(charge.lancer(essai, pilote, args.runs, args.echelle))
        return 0
    for dossier in charge.executer_campagne(pilote, args.runs, args.echelle):
        print(dossier)
    return 0


if __name__ == "__main__":
    sys.exit(main())

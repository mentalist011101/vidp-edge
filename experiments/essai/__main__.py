"""python -m experiments.essai : un essai ou une campagne, en une commande (S6-1)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from experiments.essai import plan
from experiments.essai.lancer import RACINE, campagne, lancer, lire_videos
from experiments.essai.pilote import Pilote, PiloteCompose, PiloteK3s


def pilote_depuis(args: argparse.Namespace) -> Pilote:
    if args.pilote == "compose":
        return PiloteCompose(RACINE, edges=("edge-a", "edge-b") if args.deux_edges
                             else ("edge-a",))
    if args.config is None:
        raise SystemExit("--config est requis avec --pilote k3s (voir k3s.exemple.json)")
    c = json.loads(args.config.read_text())
    return PiloteK3s(hotes=c["hotes"], cartes=c["cartes"],
                     utilisateur=c.get("utilisateur", "ubuntu"),
                     remettre_variables=c.get("remettre_variables"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m experiments.essai", description=__doc__)
    parser.add_argument("--pilote", choices=("compose", "k3s"), default="compose")
    parser.add_argument("--config", type=Path,
                        help="machines et adresses (pilote k3s) ; edge-b seulement s'il y figure")
    parser.add_argument("--deux-edges", action="store_true",
                        help="Compose : edge-b en plus (répétition, chiffres non comptés)")
    parser.add_argument("--runs", type=Path, default=RACINE / "experiments" / "runs")
    parser.add_argument("--echelle", type=float, default=1.0,
                        help="< 1 : durées raccourcies (développement, jamais une mesure)")
    sous = parser.add_subparsers(dest="commande", required=True)
    un = sous.add_parser("lancer", help="un essai")
    un.add_argument("--mode", choices=sorted(plan.MODES), required=True)
    un.add_argument("--perturbation", choices=sorted(plan.PERTURBATIONS), required=True)
    un.add_argument("--bloc", type=int, default=1)
    un.add_argument("--rang", type=int, default=1)
    c = sous.add_parser("campagne", help="une campagne dans l'ordre tiré (point 5)")
    c.add_argument("--priorite", choices=("1", "1bis"), required=True)
    c.add_argument("--blocs", type=int, nargs="*", help="seulement ces blocs (reprise)")
    args = parser.parse_args(argv)

    if args.echelle != 1.0 and args.pilote == "k3s":
        parser.error("--echelle n'est permis qu'avec le Compose de dev : un essai sur VM est une"
                     " mesure, aux durées du protocole")
    if args.deux_edges and args.pilote == "k3s":
        parser.error("--deux-edges est pour le Compose ; en k3s, edge-b vient de --config")
    pilote = pilote_depuis(args)
    videos = lire_videos()
    manquantes = [e for e in pilote.edges if e not in videos]
    if args.pilote == "k3s" and manquantes:
        parser.error(f"experiments/videos.md : empreinte de la vidéo de {', '.join(manquantes)}"
                     " manquante (point 1)")
    echelles = {k: v * args.echelle for k, v in plan.PHASES_S.items()}

    def un_essai(e: plan.Essai) -> Path:
        e.phases_s = dict(echelles)
        dossier = lancer(e, pilote, args.runs, args.echelle,
                         videos={k: v for k, v in videos.items() if k in pilote.edges})
        print(dossier, "INVALIDE" if (dossier / "INVALIDE").exists() else "", flush=True)
        return dossier

    if args.commande == "lancer":
        un_essai(plan.Essai(args.mode, args.perturbation, args.bloc, args.rang))
        return 0
    essais = [e for e in plan.campagne(args.priorite)
              if not args.blocs or e.bloc in args.blocs]
    campagne(essais, un_essai)
    return 0


if __name__ == "__main__":
    sys.exit(main())

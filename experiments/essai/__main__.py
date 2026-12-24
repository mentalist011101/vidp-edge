"""python -m experiments.essai : un essai ou une campagne, en une commande (S6-1)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from experiments.essai import plan, reprise
from experiments.essai.lancer import RACINE, lancer, lire_videos
from experiments.essai.pilote import Pilote, PiloteCompose, PiloteK3s

PRIORITES = {"1": ("1",), "1bis": ("1bis",), "1+1bis": ("1", "1bis")}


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
    c = sous.add_parser("campagne", help="une session de la campagne, reprise là où elle en est"
                                         " (points 5 et 13)")
    c.add_argument("--priorite", choices=sorted(PRIORITES), default="1+1bis",
                   help="1+1bis : la priorité 1, puis la 1 bis (point 13, règle 1)")
    c.add_argument("--membre", required=True,
                   help="pseudonyme de qui ouvre la session (membre-1…), jamais un nom de compte")
    c.add_argument("--fin-session", help="heure de fin de la session en UTC, par exemple "
                                         "2026-12-24T05:00Z : aucun essai ne la dépassera")
    c.add_argument("--remise-a-zero-min", type=float, default=reprise.REMISE_A_ZERO_S / 60,
                   help="durée de la remise à zéro comptée dans la marge de fin de session "
                        "(10 par défaut ; la plus longue relevée à la répétition T6)")
    c.add_argument("--epinglage", help="épinglage des VM, tel qu'appliqué (même texte à chaque"
                                       " session), par exemple « edge-a:0,1 cloud:2,3 »")
    c.add_argument("--pousser", metavar="BRANCHE",
                   help="pousse chaque dossier terminé ou invalide sur cette branche")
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
    videos = {k: v for k, v in videos.items() if k in pilote.edges}
    echelles = {k: v * args.echelle for k, v in plan.PHASES_S.items()}

    if args.commande == "lancer":
        e = plan.Essai(args.mode, args.perturbation, args.bloc, args.rang)
        e.phases_s = dict(echelles)
        dossier = lancer(e, pilote, args.runs, args.echelle, videos=videos)
        print(dossier, "INVALIDE" if (dossier / "INVALIDE").exists() else "", flush=True)
        return 0
    return session(args, parser, pilote, videos)


def session(args: argparse.Namespace, parser: argparse.ArgumentParser, pilote: Pilote,
            videos: dict[str, dict]) -> int:
    """Une session de la campagne (point 13)."""
    if len(pilote.edges) > 1:
        parser.error("une campagne se fait avec edge-a seul (point 1) ; une répétition à deux "
                     "Edge se lance essai par essai (« lancer »)")
    try:
        fin = reprise.lire_fin(args.fin_session) if args.fin_session else None
        s = reprise.Session(args.membre, time.time(), fin, args.epinglage, reprise.hote(),
                            remise_a_zero_s=args.remise_a_zero_min * 60)
    except ValueError as e:
        parser.error(str(e))
    refus = reprise.refus_de_demarrer(args.runs, RACINE, args.epinglage)
    if args.pousser and reprise.en_retard(RACINE, args.pousser):
        refus.append(f"la branche {args.pousser} a des essais d'une autre session : "
                     f"git pull origin {args.pousser}, puis relancer")
    if refus:
        print("Session refusée, aucune mesure (point 13, règle 5) :", *refus, sep="\n- ",
              file=sys.stderr)
        return 2
    essais = [e for prio in PRIORITES[args.priorite] for e in plan.campagne(prio, args.echelle)]

    def un_essai(e: plan.Essai, s: reprise.Session) -> Path:
        dossier = lancer(e, pilote, args.runs, args.echelle, videos=videos, session=s.json())
        print(dossier, "INVALIDE" if (dossier / "INVALIDE").exists() else "", flush=True)
        return dossier

    def apres(dossier: Path) -> None:
        erreur = reprise.pousser(dossier, RACINE, args.pousser)
        if erreur:  # l'essai reste sur le disque : à pousser à la main avant la fin
            print(f"ATTENTION, non poussé : {erreur}", file=sys.stderr, flush=True)

    reprise.session(essais, args.runs, un_essai, s, echelle=args.echelle,
                    apres=apres if args.pousser else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())

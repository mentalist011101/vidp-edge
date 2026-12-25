"""Analyse d'une campagne en deux temps (protocole, points 7 et 8).

1. `nominal` : seulement les régimes nominaux ; statistiques par configuration et proposition
   des SLO à partir des essais HY. Les SLO sont ensuite inscrits dans PROTOCOLE.md par une PR.
2. `complet --slo-segment S [--slo-sous-titre T]` : tout le reste, avec les SLO figés.

Puis `sorties` : tableaux et figures du rapport (module `sorties`), à partir des résultats déjà
écrits dans `analyse/`.

À part : `charge`, le test de charge du Cloud à deux flux (T5, module `charge`). Ses essais
(`plan.json` avec `"test": "charge"`) sont ignorés par les deux étapes de la campagne.

Les essais invalides (fichier `INVALIDE`) sont comptés et exclus. Les résultats vont dans un
dossier à part (`analyse/` par défaut, à côté de `runs/`) : les données brutes ne sont jamais
réécrites.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from experiments.analyseur import charge as ch
from experiments.analyseur import grandeurs as g
from experiments.analyseur import metriques as m
from experiments.analyseur import stats as st
from experiments.analyseur import utile as u
from experiments.analyseur.essai import FENETRE, Essai, lire

ENERGIE = Path(__file__).resolve().parents[2] / "observability" / "energie" / "energie.py"
TYPES = ("360p", "480p", "finale", "brouillon")
EDGE_MESURE = "edge-a"  # seul Edge mesuré (point 1, #207)
EDGES = ("edge-a", "edge-b")
STATS = {"p50": st.percentile(50), "p95": st.percentile(95), "p99": st.percentile(99)}


def charger(runs: Path) -> tuple[list[Essai], list[dict]]:
    """Essais valides (triés par nom) et liste des invalides avec leur raison.

    Les répétitions à deux Edge ne sont ni valides ni invalides : voir `repetitions`."""
    valides, invalides = [], []
    for dossier in sorted(p for p in runs.iterdir()
                          if (p / "plan.json").exists() and not ch.est_essai_de_charge(p)):
        essai = lire(dossier)
        if essai.repetition_deux_edges:
            continue
        if essai.invalide:
            invalides.append({"essai": essai.nom, "raison": essai.invalide})
        else:
            valides.append(essai)
    return valides, invalides


def repetitions(runs: Path) -> list[str]:
    """Répétitions à deux Edge : listées, jamais comptées (point 1, #207)."""
    return [p.name for p in sorted(runs.iterdir())
            if (p / "plan.json").exists()
            and json.loads((p / "plan.json").read_text()).get("repetition_deux_edges")]


def _latences(essai: Essai, phases: Iterable[str]) -> dict[tuple[str, str], np.ndarray]:
    """(Edge, type) → latences des événements capturés dans les phases données."""
    par = g.par_phase(essai, g.evenements(essai))
    sortie: dict[tuple[str, str], list[float]] = defaultdict(list)
    for phase in phases:
        for e in par.get(phase, []):
            sortie[e.node, e.type].append(e.latence)
    return {k: np.array(v) for k, v in sortie.items()}


def _par_configuration(essais: list[Essai]) -> dict[str, list[Essai]]:
    groupes: dict[str, list[Essai]] = defaultdict(list)
    for e in essais:
        groupes[e.configuration].append(e)
    return dict(sorted(groupes.items()))


def resumer(essais: list[Essai], phases: tuple[str, ...], tirages: int) -> dict:
    """Configuration → Edge/type → statistique → résumé (bootstrap par essai)."""
    sortie: dict = {}
    for conf, groupe in _par_configuration(essais).items():
        lat = [_latences(e, phases) for e in groupe]
        for edge in EDGES:
            for type_ in TYPES:
                par_essai = [x.get((edge, type_), np.array([])) for x in lat]
                if not any(a.size for a in par_essai):
                    continue
                sortie.setdefault(conf, {})[f"{edge}/{type_}"] = {
                    nom: st.bootstrap(par_essai, f, tirages).ligne() for nom, f in STATS.items()}
    return sortie


def etape_nominale(essais: list[Essai], tirages: int = st.TIRAGES) -> dict:
    """Statistiques des régimes nominaux et proposition des SLO (point 7, `edge-a` seul)."""
    hy = [e for e in essais if e.mode == "HY"]
    seg = [np.concatenate([x.get((EDGE_MESURE, t), np.array([])) for t in ("360p", "480p")])
           for x in (_latences(e, ("nominal",)) for e in hy)]
    fin = [x.get((EDGE_MESURE, "finale"), np.array([]))
           for x in (_latences(e, ("nominal",)) for e in hy)]
    pentes = [p for p in (m.pente_nominale(e) for e in hy) if not math.isnan(p)]
    return {
        "nominal": resumer(essais, ("nominal",), tirages),
        "slo_proposes": {
            "essais_hy": len(hy),
            "segment_s": st.slo_segment(seg) if hy else None,
            "sous_titre_s": st.slo_sous_titre(fin, pentes) if hy else None,
            "file_cloud_stable": st.file_stable(pentes),
            "pentes_travaux_par_s": pentes,
        },
    }


def _energie() -> object:
    import importlib.util

    spec = importlib.util.spec_from_file_location("vidp_energie", ENERGIE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def energie(essai: Essai, machines: Path | None, resultats: int) -> dict | None:
    """E / R par `energie.py calculer` (#157), à partir de `energie_cpu.json` (sortie de
    `energie.py collecter`, chauffe → vidange) ; R = extraits utiles des Edge de l'essai."""
    cpu = essai.dossier / "energie_cpu.json"
    if machines is None or not cpu.exists():
        return None
    module = _energie()
    return module.calculer(module.lire_machines(machines), json.loads(cpu.read_text()),
                           resultats)


def par_essai(essai: Essai, slo_segment: float, slo_sous_titre: float | None,
              machines: Path | None = None) -> dict:
    """Toutes les grandeurs d'un essai (point 6)."""
    evts = g.evenements(essai)
    debut, fin = essai.fenetre
    sortie: dict = {"essai": essai.nom, "configuration": essai.configuration,
                    "bloc": essai.bloc, "edges": {}}
    for edge in essai.edges:
        boucles = u.boucles(essai, edge)
        segs = [e for e in evts if e.node == edge and e.type in ("360p", "480p")]
        finales = [e for e in evts if e.node == edge and e.type == "finale"]
        manquantes, remarque = g.finales_manquantes(essai, edge)
        x = u.extraits_utiles(essai, edge, boucles)
        sortie["edges"][edge] = {
            "temps_de_reprise_s": g.temps_de_reprise(essai, edge),
            "pertes": {f"{v}": vars(p) | {"total": p.total}
                       for (n, v), p in g.pertes(essai).items() if n == edge},
            "finales_manquantes": manquantes, "remarque_finales": remarque,
            "part_480p_remplace": g.part_480p_remplace(essai, edge),
            "decomposition_retard": g.resume_decomposition(essai, edge),
            "wer_par_boucle": [{"boucle": b.indice, "wer": b.wer} for b in boucles],
            "extraits": vars(x),
            "violations_segment": g.episodes_de_violation(segs, slo_segment, debut, fin),
            "violations_sous_titre": (g.episodes_de_violation(finales, slo_sous_titre, debut,
                                                              fin)
                                      if slo_sous_titre is not None else None),
        }
    sortie["metriques"] = {
        "attente_octets": m.backlog(essai, "attente_octets"),
        "attente_elements": m.backlog(essai, "attente_elements"),
        "travaux_attente": m.backlog(essai, "travaux_attente"),
        "changements_par_heure": {f"{n}/{f}": v
                                  for (n, f), v in m.changements_par_heure(essai).items()},
        "envois_repetes": m.hausse_par_noeud(essai, "envois_deja_recu"),
        "incertitude_horloge_s": m.incertitude_horloge(essai),
        "octets_wan_par_minute": m.octets_wan(essai),
        "cpu_machine": m.par_phase(essai, "cpu_machine", ("moyenne", "p95")),
        "cpu_conteneur": m.par_phase(essai, "cpu_conteneur", ("moyenne", "p95")),
        "wss_conteneur": m.par_phase(essai, "wss_conteneur", ("max", "mediane")),
        "memoire_machine": m.par_phase(essai, "memoire_machine", ("max", "mediane")),
    }
    utiles = sum(x["extraits"]["utiles"] for x in sortie["edges"].values())
    sortie["energie"] = energie(essai, machines, utiles)
    horloge = sortie["metriques"]["incertitude_horloge_s"]
    sortie["alertes"] = [f"incertitude d'horloge {n} = {v:.3f} s > {m.HORLOGE_MAX_S} s"
                         for n, v in horloge.items() if v > m.HORLOGE_MAX_S]
    return sortie


def volume_evite(lignes: list[dict]) -> dict[str, float]:
    """(octets Edge → Cloud par minute en CO − mode testé) / CO, même perturbation, même Edge,
    même bloc (point 6). Clé : « configuration/bloc/edge »."""
    co = {(r["configuration"].split("-")[1], r["bloc"], k.split("→")[0]): v
          for r in lignes if r["configuration"].startswith("CO-")
          for k, v in r["metriques"]["octets_wan_par_minute"].items() if k.endswith("→cloud")}
    sortie = {}
    for r in lignes:
        if r["configuration"].startswith("CO-"):
            continue
        pert = r["configuration"].split("-")[1]
        for k, v in r["metriques"]["octets_wan_par_minute"].items():
            ref = co.get((pert, r["bloc"], k.split("→")[0]))
            if k.endswith("→cloud") and ref:
                sortie[f"{r['configuration']}/b{r['bloc']}/{k.split('→')[0]}"] = (ref - v) / ref
    return sortie


def decision_d5(essais: list[Essai], lignes: list[dict], tirages: int) -> dict | None:
    """Règle de décision des seuils de D5 (point 11) ; None sans essais HY-P4 et EF-P4."""
    def p95_par_bloc(mode: str) -> dict[int, np.ndarray]:
        return {e.bloc: _latences(e, ("perturbation", "recuperation")).get(
                    (EDGE_MESURE, "360p"), np.array([]))
                for e in essais if e.configuration == f"{mode}-P4"}
    hy, ef = p95_par_bloc("HY"), p95_par_bloc("EF")
    if not hy or not ef:
        return None
    diff = st.difference_par_bloc(hy, ef, st.percentile(95), tirages)
    p95_ef = st.percentile(95)(np.concatenate(list(ef.values())))
    changements = [v for r in lignes if r["configuration"].startswith("HY-")
                   for v in r["metriques"]["changements_par_heure"].values()]
    utilite = st.verdict_utilite(diff, p95_ef)
    stable = st.verdict_stabilite(changements)
    return {"difference_p95_360p_hy_moins_ef": diff.ligne(), "p95_ef_s": p95_ef,
            "marge_s": max(1.0, 0.1 * p95_ef), "utilite": utilite,
            "stabilite": stable, "changements_par_heure_max": max(changements, default=None),
            "decision": st.decision_d5(stable, utilite)}


def decomposition_par_configuration(essais: list[Essai]) -> dict:
    """Configuration → type → phase → part → {n, mediane, p95}, événements de `edge-a` de tous
    les essais de la configuration réunis (point 6). `attente_wan` mêle les deux horloges :
    l'incertitude d'horloge de chaque essai s'y applique."""
    sortie: dict = {}
    for conf, groupe in _par_configuration(essais).items():
        valeurs: dict = defaultdict(list)
        for e in groupe:
            for d in g.decomposition(e, EDGE_MESURE):
                phase = e.phase(d.capture)
                if phase not in FENETRE:
                    continue
                for part in g.PARTS:
                    if getattr(d, part) is not None:
                        valeurs[d.type, phase, part].append(getattr(d, part))
        for (type_, phase, part), v in sorted(valeurs.items()):
            (sortie.setdefault(conf, {}).setdefault(type_, {}).setdefault(phase, {}))[part] = {
                "n": len(v), "mediane": float(np.median(v)), "p95": float(np.percentile(v, 95))}
    return sortie


def etape_complete(essais: list[Essai], slo_segment: float, slo_sous_titre: float | None,
                   tirages: int = st.TIRAGES, machines: Path | None = None) -> dict:
    lignes = [par_essai(e, slo_segment, slo_sous_titre, machines) for e in essais]
    par_phase = {phase: resumer(essais, (phase,), tirages) for phase in FENETRE}
    par_phase["fenetre"] = resumer(essais, FENETRE, tirages)
    return {"slo": {"segment_s": slo_segment, "sous_titre_s": slo_sous_titre},
            "par_phase": par_phase, "essais": lignes, "volume_evite": volume_evite(lignes),
            "decomposition_retard": decomposition_par_configuration(essais),
            "decomposition_parts_deux_horloges": list(g.PARTS_DEUX_HORLOGES),
            "decision_d5": decision_d5(essais, lignes, tirages)}


def _json(objet: object) -> str:
    def defaut(x: object) -> object:
        if isinstance(x, np.generic):
            return x.item()
        raise TypeError(type(x))
    return json.dumps(objet, indent=1, ensure_ascii=False, default=defaut,
                      allow_nan=True) + "\n"


def texte(resultat: dict) -> str:
    """Résumé lisible : p95 et p99 de chaque configuration (fenêtre ou nominal)."""
    lignes = [f"Essais valides : {resultat['valides']} ; invalides : {len(resultat['invalides'])}"]
    tableau = resultat.get("nominal") or resultat.get("par_phase", {}).get("fenetre", {})
    lignes.append("configuration | edge/type | p95 [IC 95 %] (min–max par essai) | p99")
    for conf, series in tableau.items():
        for cle, s in series.items():
            p95, p99 = s["p95"], s["p99"]
            p99_txt = f"{p99['valeur']:.1f}" if p99["rapporte"] else "non rapporté (< 1 000)"
            lignes.append(f"{conf} | {cle} | {p95['valeur']:.1f} [{p95['ic95_bas']:.1f} ; "
                          f"{p95['ic95_haut']:.1f}] ({p95['min_essai']:.1f}–"
                          f"{p95['max_essai']:.1f}) | {p99_txt}")
    if "slo_proposes" in resultat:
        lignes.append(f"SLO proposés : {resultat['slo_proposes']}")
    if resultat.get("decision_d5"):
        lignes.append(f"Décision D5 : {resultat['decision_d5']['decision']}")
    return "\n".join(lignes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m experiments.analyseur",
                                     description=__doc__.splitlines()[0])
    parser.add_argument("etape", choices=("nominal", "complet", "charge", "sorties"))
    parser.add_argument("runs", type=Path, help="dossier des essais (experiments/runs)")
    parser.add_argument("-o", "--sortie", type=Path, help="dossier des résultats")
    parser.add_argument("--slo-segment", type=float, help="SLO figé d'un segment (s)")
    parser.add_argument("--slo-sous-titre", type=float, help="SLO figé d'un sous-titre (s)")
    parser.add_argument("--tirages", type=int, default=st.TIRAGES)
    parser.add_argument("--machines", type=Path,
                        help="description des machines pour energie.py (TOML)")
    args = parser.parse_args(argv)
    sortie = args.sortie or args.runs.parent / "analyse"
    if args.etape == "sorties":
        # Tableaux et figures du rapport, à partir des résultats déjà écrits dans `analyse/`.
        from experiments.analyseur import sorties

        print(json.dumps(sorties.produire(sortie, args.runs), ensure_ascii=False, indent=1))
        return 0
    if args.etape == "charge":
        resultat = ch.analyser(args.runs, args.tirages)
        sortie.mkdir(parents=True, exist_ok=True)
        (sortie / "charge.json").write_text(_json(resultat))
        (sortie / "charge.txt").write_text(ch.texte(resultat) + "\n")
        print(ch.texte(resultat))
        return 0
    if args.etape == "complet" and args.slo_segment is None:
        parser.error("l'étape complète demande les SLO figés (--slo-segment), point 7")
    essais, invalides = charger(args.runs)
    if args.etape == "nominal":
        resultat = etape_nominale(essais, args.tirages)
    else:
        resultat = etape_complete(essais, args.slo_segment, args.slo_sous_titre, args.tirages,
                                  args.machines)
    resultat = {"etape": args.etape, "valides": len(essais), "invalides": invalides,
                "repetitions_deux_edges_non_comptees": repetitions(args.runs)} | resultat
    sortie.mkdir(parents=True, exist_ok=True)
    (sortie / f"{args.etape}.json").write_text(_json(resultat))
    (sortie / f"{args.etape}.txt").write_text(texte(resultat) + "\n")
    print(texte(resultat))
    return 0


if __name__ == "__main__":
    sys.exit(main())

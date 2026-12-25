"""Tableaux et figures du rapport (#38), calculés à partir des résultats de l'analyseur.

Entrées, dans le dossier d'analyse (`analyse/` par défaut) :
- `complet.json` : étape `complet` de la campagne (points 6 à 11) ;
- `charge.json` : test de charge du Cloud à deux flux (T5), s'il existe ;
- en option, le dossier des essais (`--runs`) pour les courbes de backlog (point 6 : « on
  rapporte la courbe »), qui ne sont pas dans `complet.json`.

Sorties, dans `analyse/rapport/` : `tableaux.md` (tous les tableaux, prêts à coller dans le
rapport), un CSV par tableau, et des figures PNG. Rien n'est saisi à la main : relancer la
commande après une nouvelle analyse refait tout. Seul `edge-a` est mesuré (point 1, #207).

Un scénario est une perturbation (P1 à P4, point 3) ; dans chaque scénario, une ligne par mode
(CO, EF, HY).
"""

from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path

EDGE = "edge-a"
MODES = ("CO", "EF", "HY")
PHASES = ("nominal", "perturbation", "recuperation", "retour")
TYPES = ("360p", "480p", "finale", "brouillon")
PARTS = ("edge", "attente_wan", "cloud")
MODELES_ENERGIE = ("ccf", "boavizta")
# Palette catégorielle validée (compétence dataviz, palette de référence, mode clair), dans
# l'ordre fixe : une couleur par entité, la même dans toutes les figures.
COULEURS_MODE = {"CO": "#257de0", "EF": "#f47230", "HY": "#00b894"}
COULEURS_PART = {"edge": "#f2a600", "attente_wan": "#ee7fac", "cloud": "#008a17"}
COULEURS_FLUX = {"1F": "#6a4ce2", "2F": "#ec4647"}
TEXTE, TEXTE_SECONDAIRE, GRILLE = "#191919", "#666666", "#e5e5e5"
NOMS_PHASE = {"nominal": "nominal", "perturbation": "perturbation",
              "recuperation": "récupération", "retour": "retour"}


# --- Petits outils -------------------------------------------------------------------------


def _mediane(valeurs: Iterable[float | None]) -> float | None:
    v = [x for x in valeurs if x is not None and not math.isnan(x)]
    return statistics.median(v) if v else None


def _etendue(valeurs: Iterable[float | None]) -> tuple[float, float] | None:
    v = [x for x in valeurs if x is not None and not math.isnan(x)]
    return (min(v), max(v)) if v else None


def _nb(x: float | None, chiffres: int = 1, suffixe: str = "") -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    return f"{x:.{chiffres}f}".replace(".", ",") + suffixe


def _ic(resume: dict | None, chiffres: int = 1) -> str:
    """« valeur [bas ; haut] », ou « non rapporté » pour un p99 sur moins de 1 000 événements."""
    if not resume:
        return "—"
    if not resume.get("rapporte", True):
        return "non rapporté (< 1 000)"
    return (f"{_nb(resume['valeur'], chiffres)} [{_nb(resume['ic95_bas'], chiffres)} ; "
            f"{_nb(resume['ic95_haut'], chiffres)}]")


def _med_etendue(valeurs: list[float | None], chiffres: int = 1, facteur: float = 1.0) -> str:
    v = [x * facteur for x in valeurs if x is not None and not math.isnan(x)]
    if not v:
        return "—"
    return f"{_nb(statistics.median(v), chiffres)} ({_nb(min(v), chiffres)}–" \
           f"{_nb(max(v), chiffres)})"


def scenario(configuration: str) -> tuple[str, str]:
    """« HY-P1 » → (« P1 », « HY »)."""
    mode, pert = configuration.split("-", 1)
    return pert, mode


def configurations(resultat: dict) -> list[str]:
    """Configurations présentes, triées par scénario puis par mode."""
    confs = {ligne["configuration"] for ligne in resultat.get("essais", [])}
    confs |= set(resultat.get("par_phase", {}).get("fenetre", {}))
    return sorted(confs, key=lambda c: (scenario(c)[0], MODES.index(scenario(c)[1])
                                        if scenario(c)[1] in MODES else 9))


class Tableau:
    """Un tableau : titre, en-têtes, lignes ; rendu en Markdown et en CSV."""

    def __init__(self, nom: str, titre: str, entetes: list[str], note: str = "") -> None:
        self.nom, self.titre, self.entetes, self.note = nom, titre, entetes, note
        self.lignes: list[list[str]] = []

    def ajouter(self, *cellules: str) -> None:
        self.lignes.append(list(cellules))

    def markdown(self) -> str:
        sortie = [f"### {self.titre}", "", "| " + " | ".join(self.entetes) + " |",
                  "|" + "|".join("---" for _ in self.entetes) + "|"]
        sortie += ["| " + " | ".join(ligne) + " |" for ligne in self.lignes]
        if not self.lignes:
            sortie.append("| " + " | ".join(["—"] * len(self.entetes)) + " |")
        if self.note:
            sortie += ["", self.note]
        return "\n".join(sortie)

    def ecrire_csv(self, dossier: Path) -> None:
        with (dossier / f"{self.nom}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(self.entetes)
            w.writerows(self.lignes)


def _par_configuration(resultat: dict) -> dict[str, list[dict]]:
    groupes: dict[str, list[dict]] = defaultdict(list)
    for ligne in resultat.get("essais", []):
        groupes[ligne["configuration"]].append(ligne)
    return groupes


def _edge(ligne: dict) -> dict:
    return ligne.get("edges", {}).get(EDGE, {})


# --- Tableaux de la campagne ---------------------------------------------------------------


def tableau_latence(resultat: dict) -> Tableau:
    t = Tableau("latence", "Latence de l'événement au résultat, fenêtre mesurée (s)",
                ["Scénario", "Mode", "Type", "p50 [IC 95 %]", "p95 [IC 95 %]", "p99 [IC 95 %]",
                 "p95 min–max par essai", "Essais", "Événements"],
                "Intervalles par bootstrap par essai entier (point 8) ; `edge-a` seul.")
    fenetre = resultat.get("par_phase", {}).get("fenetre", {})
    for conf in configurations(resultat):
        pert, mode = scenario(conf)
        for type_ in TYPES:
            s = fenetre.get(conf, {}).get(f"{EDGE}/{type_}")
            if not s:
                continue
            p95 = s["p95"]
            t.ajouter(pert, mode, type_, _ic(s["p50"]), _ic(p95), _ic(s["p99"]),
                      f"{_nb(p95['min_essai'])}–{_nb(p95['max_essai'])}", str(p95["essais"]),
                      str(p95["evenements"]))
    return t


def tableau_par_phase(resultat: dict) -> Tableau:
    t = Tableau("latence_par_phase", "p95 de la latence par phase (s)",
                ["Scénario", "Mode", "Type"] + [NOMS_PHASE[p] for p in PHASES],
                "Valeur et intervalle à 95 % ; `edge-a` seul.")
    par_phase = resultat.get("par_phase", {})
    for conf in configurations(resultat):
        pert, mode = scenario(conf)
        for type_ in ("360p", "finale"):
            cellules = [_ic(par_phase.get(p, {}).get(conf, {}).get(f"{EDGE}/{type_}",
                                                                   {}).get("p95"))
                        for p in PHASES]
            if any(c != "—" for c in cellules):
                t.ajouter(pert, mode, type_, *cellules)
    return t


def _pertes_totales(ligne: dict) -> int:
    return sum(p.get("total", 0) for p in _edge(ligne).get("pertes", {}).values())


def tableau_resilience(resultat: dict) -> Tableau:
    t = Tableau("resilience", "Résilience par scénario",
                ["Scénario", "Mode", "Essais", "Temps de reprise (s)", "Non repris",
                 "Pertes (éléments)", "Finales manquantes", "480p remplacé (%)",
                 "Backlog Edge max (Mo)", "Retour au nominal (s)", "Travaux Cloud max"],
                "Médiane des essais (min–max entre parenthèses) ; `edge-a` seul.")
    for conf in configurations(resultat):
        pert, mode = scenario(conf)
        lignes = _par_configuration(resultat).get(conf, [])
        if not lignes:
            continue
        reprise = [_edge(x).get("temps_de_reprise_s") for x in lignes]
        backlog = [x["metriques"].get("attente_octets", {}).get(EDGE, {}) for x in lignes]
        travaux = [max((v.get("maximum") or 0 for v in
                        x["metriques"].get("travaux_attente", {}).values()), default=None)
                   for x in lignes]
        t.ajouter(pert, mode, str(len(lignes)), _med_etendue(reprise, 0),
                  str(sum(r is None for r in reprise)),
                  _med_etendue([float(_pertes_totales(x)) for x in lignes], 0),
                  _med_etendue([float(len(_edge(x).get("finales_manquantes") or []))
                                for x in lignes], 0),
                  _med_etendue([_edge(x).get("part_480p_remplace") for x in lignes], 1, 100),
                  _med_etendue([b.get("maximum") for b in backlog], 1, 1e-6),
                  _med_etendue([b.get("retour_nominal_s") for b in backlog], 0),
                  _med_etendue(travaux, 0))
    return t


def _octets_vers_cloud(ligne: dict) -> float | None:
    return ligne["metriques"].get("octets_wan_par_minute", {}).get(f"{EDGE}→cloud")


def tableau_reseau(resultat: dict) -> Tableau:
    t = Tableau("reseau", "Réseau : octets WAN et volume évité",
                ["Scénario", "Mode", "Octets edge-a → Cloud (Mo par minute de vidéo)",
                 "Volume évité par rapport à CO (%)"],
                "Médiane des essais (min–max) ; volume évité : même perturbation, même bloc "
                "(point 6).")
    evite: dict[str, list[float]] = defaultdict(list)
    for cle, v in resultat.get("volume_evite", {}).items():
        conf, _bloc, edge = cle.split("/")
        if edge == EDGE:
            evite[conf].append(v)
    for conf in configurations(resultat):
        pert, mode = scenario(conf)
        lignes = _par_configuration(resultat).get(conf, [])
        if lignes:
            t.ajouter(pert, mode, _med_etendue([_octets_vers_cloud(x) for x in lignes], 2,
                                               1e-6),
                      "référence" if mode == "CO" else _med_etendue(evite.get(conf, []), 1,
                                                                     100))
    return t


def _cpu_perturbation(ligne: dict) -> float | None:
    return ligne["metriques"].get("cpu_machine", {}).get(EDGE, {}).get(
        "perturbation", {}).get("moyenne")


def _wss_max(ligne: dict) -> float | None:
    valeurs = [phase.get("max") for cle, phases in
               ligne["metriques"].get("wss_conteneur", {}).items() if cle.startswith(EDGE)
               for phase in phases.values()]
    valeurs = [v for v in valeurs if v is not None]
    return max(valeurs) if valeurs else None


def _energie(ligne: dict, modele: str) -> float | None:
    e = ligne.get("energie") or {}
    return e.get("modeles", {}).get(modele, {}).get("wh_par_resultat")


def tableau_ressources(resultat: dict) -> Tableau:
    t = Tableau("ressources", "Ressources et énergie",
                ["Scénario", "Mode", "CPU edge-a en perturbation (cœurs)",
                 "WSS max d'un conteneur d'edge-a (Mo)",
                 "Énergie par résultat utile, CCF (Wh)",
                 "Énergie par résultat utile, Boavizta (Wh)"],
                "Médiane des essais (min–max). Énergie : périmètre Edge + Cloud, selon SCI (D8).")
    for conf in configurations(resultat):
        pert, mode = scenario(conf)
        lignes = _par_configuration(resultat).get(conf, [])
        if lignes:
            t.ajouter(pert, mode, _med_etendue([_cpu_perturbation(x) for x in lignes], 2),
                      _med_etendue([_wss_max(x) for x in lignes], 0, 1e-6),
                      *(_med_etendue([_energie(x, m) for x in lignes], 3)
                        for m in MODELES_ENERGIE))
    return t


def tableau_decomposition(resultat: dict) -> Tableau:
    t = Tableau("decomposition", "Décomposition du retard, médiane par étape (s)",
                ["Scénario", "Mode", "Type", "Phase", "Edge", "Attente et WAN", "Cloud",
                 "Événements"],
                "`attente_wan` mêle les horloges de l'Edge et du Cloud : l'incertitude "
                "d'horloge de chaque essai s'y applique (point 6).")
    decomp = resultat.get("decomposition_retard", {})
    for conf in configurations(resultat):
        pert, mode = scenario(conf)
        for type_ in ("360p", "finale"):
            for phase in PHASES:
                parts = decomp.get(conf, {}).get(type_, {}).get(phase)
                if not parts:
                    continue
                t.ajouter(pert, mode, type_, NOMS_PHASE[phase],
                          *(_nb(parts.get(p, {}).get("mediane"), 2) for p in PARTS),
                          str(max(p.get("n", 0) for p in parts.values())))
    return t


def tableau_d5(resultat: dict) -> Tableau:
    t = Tableau("decision_d5", "Règle de décision des seuils de D5 (point 11)",
                ["p95 360p HY − EF en P4 (s) [IC 95 %]", "Marge (s)", "Utilité",
                 "Changements par heure (max)", "Stabilité", "Décision"])
    d = resultat.get("decision_d5")
    if d:
        diff = d["difference_p95_360p_hy_moins_ef"]
        t.ajouter(f"{_nb(diff['difference'], 2)} [{_nb(diff['ic95_bas'], 2)} ; "
                  f"{_nb(diff['ic95_haut'], 2)}]", _nb(d["marge_s"], 2), d["utilite"],
                  _nb(d.get("changements_par_heure_max"), 1),
                  "stable" if d["stabilite"] else "instable", d["decision"])
    return t


# --- Tableaux du test de charge (T5) -------------------------------------------------------


def tableaux_charge(charge: dict) -> list[Tableau]:
    a = Tableau("charge_regle_a",
                "Test de charge, règle A : la file de retranscription tient-elle ?",
                ["Configuration", "Essais", "Pente (blocs/min) [IC 95 %]", "Verdict",
                 "Arrivées (blocs/min)", "Débit D (blocs/min)", "vCPU extrapolés"],
                "Extrapolation linéaire, déclarée comme telle (protocole, règle A).")
    for conf, r in charge.get("regle_a", {}).items():
        a.ajouter(conf, str(r["essais"]), _ic(r["pente_par_min"], 2),
                  "stable" if r["stable"] else "instable", _nb(r["arrivees_par_min"], 2),
                  _nb(r["debit_par_min"], 2), _nb(r.get("vcpu_extrapoles"), 1))
    b = Tableau("charge_regle_b", "Test de charge, règle B : la vidéo est-elle protégée ?",
                ["Flux/variante", "Rôle", "p95 en 1F (s)", "p95 2F − 1F (s) [IC 95 %]",
                 "Marge (s)", "Verdict"],
                "Bootstrap par paire ; marge max(1 s ; 10 % du p95 en 1F).")
    for cle in ("regle_b", "regle_b_480p_rapporte"):
        r = charge.get(cle)
        if not r:
            continue
        d = r["difference_2F_moins_1F"]
        b.ajouter(f"{r['flux']}/{r['variante']}", "décide" if r["decide"] else "rapporté",
                  _nb(r["p95_1F_s"], 2), f"{_nb(d['difference'], 2)} [{_nb(d['ic95_bas'], 2)}"
                  f" ; {_nb(d['ic95_haut'], 2)}]", _nb(r["marge_s"], 2), r["verdict"])
    return [a, b]


def tableaux(resultat: dict | None, charge: dict | None) -> list[Tableau]:
    sortie: list[Tableau] = []
    if resultat:
        sortie += [f(resultat) for f in (tableau_latence, tableau_par_phase, tableau_resilience,
                                         tableau_reseau, tableau_ressources,
                                         tableau_decomposition, tableau_d5)]
    if charge:
        sortie += tableaux_charge(charge)
    return sortie


# --- Figures --------------------------------------------------------------------------------


def _pyplot():  # noqa: ANN202 — import tardif : matplotlib n'est utile qu'ici
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.size": 9, "axes.edgecolor": GRILLE, "axes.labelcolor": TEXTE,
        "xtick.color": TEXTE_SECONDAIRE, "ytick.color": TEXTE_SECONDAIRE,
        "axes.grid": True, "grid.color": GRILLE, "grid.linewidth": 0.6,
        "axes.axisbelow": True, "axes.spines.top": False, "axes.spines.right": False,
        "legend.frameon": False, "savefig.dpi": 200, "savefig.bbox": "tight"})
    return plt


def _scenarios(confs: list[str]) -> list[str]:
    return sorted({scenario(c)[0] for c in confs})


def _sous_figures(plt, n: int, largeur: float = 3.2, hauteur: float = 2.8):  # noqa: ANN001,ANN202
    fig, axes = plt.subplots(1, max(n, 1), figsize=(largeur * max(n, 1), hauteur),
                             sharey=True, squeeze=False)
    return fig, list(axes[0])


def _legende_modes(fig, modes: Iterable[str]) -> None:  # noqa: ANN001
    from matplotlib.patches import Patch

    fig.legend(handles=[Patch(color=COULEURS_MODE[m], label=m) for m in modes],
               loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.08))


def figure_latence_p95(resultat: dict, chemin: Path) -> bool:
    """p95 de la latence sur la fenêtre, par scénario et par mode, avec l'intervalle à 95 %.
    Une ligne par type (segment 360p, sous-titre final), chacune avec sa propre échelle : les
    deux grandeurs diffèrent d'un ordre de grandeur."""
    fenetre = resultat.get("par_phase", {}).get("fenetre", {})
    confs = [c for c in configurations(resultat) if c in fenetre]
    types = [t for t in ("360p", "finale")
             if any(f"{EDGE}/{t}" in fenetre[c] for c in confs)]
    if not confs or not types:
        return False
    plt = _pyplot()
    scen = _scenarios(confs)
    fig, grille = plt.subplots(len(types), len(scen), figsize=(2.6 * len(scen) + 0.6,
                                                               2.4 * len(types)),
                               sharey="row", squeeze=False)
    for ligne, type_ in zip(grille, types, strict=True):
        for ax, pert in zip(ligne, scen, strict=True):
            modes = [m for m in MODES if f"{m}-{pert}" in fenetre]
            for i, mode in enumerate(modes):
                p95 = fenetre[f"{mode}-{pert}"].get(f"{EDGE}/{type_}", {}).get("p95")
                if not p95:
                    continue
                ax.bar(i, p95["valeur"], 0.7, color=COULEURS_MODE[mode])
                ax.errorbar(i, p95["valeur"], yerr=[[p95["valeur"] - p95["ic95_bas"]],
                                                    [p95["ic95_haut"] - p95["valeur"]]],
                            color=TEXTE, capsize=2, linewidth=0.8)
            ax.set_xticks(range(len(modes)), modes)
            ax.set_xlim(-0.6, len(MODES) - 0.4)
            if type_ == types[0]:
                ax.set_title(pert, color=TEXTE)
        nom = "segment 360p" if type_ == "360p" else "sous-titre final"
        ligne[0].set_ylabel(f"p95, {nom} (s)")
    fig.tight_layout()
    fig.savefig(chemin)
    plt.close(fig)
    return True


def figure_par_phase(resultat: dict, chemin: Path, type_: str = "360p") -> bool:
    """p95 par phase, une courbe par mode, un panneau par scénario."""
    par_phase = resultat.get("par_phase", {})
    confs = [c for c in configurations(resultat)
             if any(c in par_phase.get(p, {}) for p in PHASES)]
    if not confs:
        return False
    plt = _pyplot()
    scen = _scenarios(confs)
    fig, axes = _sous_figures(plt, len(scen))
    for ax, pert in zip(axes, scen, strict=True):
        for mode in MODES:
            ys = [par_phase.get(p, {}).get(f"{mode}-{pert}", {}).get(f"{EDGE}/{type_}",
                                                                      {}).get("p95")
                  for p in PHASES]
            if not any(ys):
                continue
            xs = [i for i, y in enumerate(ys) if y]
            ax.plot(xs, [ys[i]["valeur"] for i in xs], color=COULEURS_MODE[mode],
                    linewidth=2, marker="o", markersize=4, label=mode)
            ax.fill_between(xs, [ys[i]["ic95_bas"] for i in xs],
                            [ys[i]["ic95_haut"] for i in xs], color=COULEURS_MODE[mode],
                            alpha=0.15, linewidth=0)
        ax.set_xticks(range(len(PHASES)), [NOMS_PHASE[p] for p in PHASES], rotation=30)
        ax.set_title(pert, color=TEXTE)
    axes[0].set_ylabel(f"p95 de la latence {type_} (s)")
    _legende_modes(fig, MODES)
    fig.savefig(chemin)
    plt.close(fig)
    return True


def _figure_par_essai(resultat: dict, chemin: Path, valeur: Callable[[dict], float | None],
                      etiquette: str, facteur: float = 1.0) -> bool:
    """Une valeur par essai, en points, une colonne par configuration (médiane en trait)."""
    groupes = _par_configuration(resultat)
    confs = [c for c in configurations(resultat) if c in groupes]
    points = {c: [v * facteur for v in (valeur(x) for x in groupes[c]) if v is not None]
              for c in confs}
    if not any(points.values()):
        return False
    plt = _pyplot()
    fig, ax = plt.subplots(figsize=(max(4.0, 0.7 * len(confs) + 1), 3.0))
    for i, c in enumerate(confs):
        mode = scenario(c)[1]
        couleur = COULEURS_MODE.get(mode, TEXTE_SECONDAIRE)
        ys = points[c]
        if ys:
            xs = [i + (k - (len(ys) - 1) / 2) * 0.08 for k in range(len(ys))]
            ax.scatter(xs, ys, s=22, color=couleur, edgecolor="white", linewidth=0.8,
                       zorder=3)
            ax.hlines(statistics.median(ys), i - 0.3, i + 0.3, color=TEXTE, linewidth=1.2)
    ax.set_xticks(range(len(confs)), confs, rotation=45, ha="right")
    ax.set_ylabel(etiquette)
    _legende_modes(fig, [m for m in MODES if any(scenario(c)[1] == m for c in confs)])
    fig.savefig(chemin)
    plt.close(fig)
    return True


def figure_decomposition(resultat: dict, chemin: Path) -> bool:
    """Médiane de chaque étape du retard, en barres empilées, par configuration (perturbation
    et nominal), pour le 360p et le sous-titre final."""
    decomp = resultat.get("decomposition_retard", {})
    confs = [c for c in configurations(resultat) if c in decomp]
    if not confs:
        return False
    types = [t for t in ("360p", "finale") if any(t in decomp[c] for c in confs)]
    if not types:
        return False
    plt = _pyplot()
    fig, axes = plt.subplots(1, len(types), figsize=(4.5 * len(types),
                                                     max(2.5, 0.32 * len(confs) * 2 + 1)),
                             squeeze=False)
    for ax, type_ in zip(axes[0], types, strict=True):
        etiquettes, y = [], 0
        for c in confs:
            for phase in ("nominal", "perturbation"):
                parts = decomp[c].get(type_, {}).get(phase)
                if not parts:
                    continue
                gauche = 0.0
                for p in PARTS:
                    v = parts.get(p, {}).get("mediane")
                    if v is None:
                        continue
                    ax.barh(y, v, left=gauche, height=0.7, color=COULEURS_PART[p],
                            edgecolor="white", linewidth=1)
                    gauche += v
                etiquettes.append(f"{c} · {NOMS_PHASE[phase]}")
                y += 1
        ax.set_yticks(range(len(etiquettes)), etiquettes)
        ax.invert_yaxis()
        ax.set_xlabel("médiane (s)")
        ax.set_title("segment 360p" if type_ == "360p" else "sous-titre final", color=TEXTE)
    from matplotlib.patches import Patch

    noms = {"edge": "Edge", "attente_wan": "attente et WAN", "cloud": "Cloud"}
    fig.legend(handles=[Patch(color=COULEURS_PART[p], label=noms[p]) for p in PARTS],
               loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.06))
    fig.tight_layout()
    fig.savefig(chemin)
    plt.close(fig)
    return True


def figure_charge(charge: dict, chemin: Path) -> bool:
    """Règle A (pente de la file, 1F et 2F) et règle B (différence des p95 et marge)."""
    a, b = charge.get("regle_a", {}), charge.get("regle_b")
    if not a and not b:
        return False
    plt = _pyplot()
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.5, 2.8))
    for i, (conf, r) in enumerate(a.items()):
        p = r["pente_par_min"]
        ax1.errorbar(i, p["valeur"], yerr=[[p["valeur"] - p["ic95_bas"]],
                                           [p["ic95_haut"] - p["valeur"]]],
                     fmt="o", color=COULEURS_FLUX.get(conf, TEXTE), capsize=3, markersize=6)
    ax1.axhline(0, color=TEXTE_SECONDAIRE, linewidth=0.8)
    ax1.set_xticks(range(len(a)), list(a))
    ax1.set_xlim(-0.6, len(a) - 0.4)
    ax1.set_ylabel("pente de la file (blocs/min)")
    ax1.set_title("A : la file tient-elle ?", color=TEXTE)
    rangs = [r for r in (b, charge.get("regle_b_480p_rapporte")) if r]
    for i, r in enumerate(rangs):
        d = r["difference_2F_moins_1F"]
        if d["difference"] is None or math.isnan(d["difference"]):
            continue
        ax2.errorbar(d["difference"], i, xerr=[[d["difference"] - d["ic95_bas"]],
                                               [d["ic95_haut"] - d["difference"]]],
                     fmt="o", color=COULEURS_FLUX["2F"], capsize=3, markersize=6)
        ax2.vlines(r["marge_s"], i - 0.3, i + 0.3, color=TEXTE, linestyle="--", linewidth=1)
    ax2.axvline(0, color=TEXTE_SECONDAIRE, linewidth=0.8)
    ax2.set_yticks(range(len(rangs)), [f"{r['flux']}/{r['variante']} ({r['verdict']})"
                                       for r in rangs])
    ax2.set_ylim(-0.6, len(rangs) - 0.4)
    ax2.set_xlabel("p95 de l'envoi, 2F − 1F (s) ; tirets : marge")
    ax2.set_title("B : la vidéo est-elle protégée ?", color=TEXTE)
    fig.tight_layout()
    fig.savefig(chemin)
    plt.close(fig)
    return True


def figure_backlog(runs: Path, chemin: Path) -> bool:
    """Courbe du backlog de `edge-a` (octets en attente), une courbe par essai, temps compté
    depuis le début de la perturbation ; un panneau par scénario (point 6)."""
    from experiments.analyseur import metriques as m
    from experiments.analyseur.essai import lire

    def campagne(p: Path) -> bool:  # les essais du test de charge (T5) ont leur propre plan
        plan = p / "plan.json"
        return plan.exists() and json.loads(plan.read_text()).get("test") != "charge"

    courbes: dict[str, list[tuple[str, list[float], list[float]]]] = defaultdict(list)
    for dossier in sorted(p for p in runs.iterdir() if campagne(p)):
        essai = lire(dossier)
        if essai.invalide or essai.repetition_deux_edges:
            continue
        debut = essai.phases["perturbation"][0]
        for s in m.series(essai, "attente_octets"):
            if s.label("node") == EDGE:
                courbes[essai.perturbation].append(
                    (essai.mode, [(t - debut) / 60 for t in s.t], [v / 1e6 for v in s.v]))
    if not courbes:
        return False
    plt = _pyplot()
    scen = sorted(courbes)
    fig, axes = _sous_figures(plt, len(scen), largeur=3.4)
    for ax, pert in zip(axes, scen, strict=True):
        for mode, xs, ys in courbes[pert]:
            ax.plot(xs, ys, color=COULEURS_MODE.get(mode, TEXTE_SECONDAIRE), linewidth=1.2,
                    alpha=0.8)
        ax.axvline(0, color=TEXTE_SECONDAIRE, linewidth=0.8, linestyle="--")
        ax.set_title(pert, color=TEXTE)
        ax.set_xlabel("minutes depuis le début de la perturbation")
    axes[0].set_ylabel("backlog de edge-a (Mo)")
    _legende_modes(fig, sorted({mo for c in courbes.values() for mo, _, _ in c},
                               key=MODES.index))
    fig.savefig(chemin)
    plt.close(fig)
    return True


def figures(resultat: dict | None, charge: dict | None, runs: Path | None,
            dossier: Path) -> list[str]:
    """Écrit les figures possibles ; rend la liste des fichiers écrits."""
    faites = []

    def faire(nom: str, ok: bool) -> None:
        if ok:
            faites.append(nom)
    if resultat:
        faire("latence_p95.png", figure_latence_p95(resultat, dossier / "latence_p95.png"))
        faire("latence_par_phase_360p.png",
              figure_par_phase(resultat, dossier / "latence_par_phase_360p.png"))
        faire("temps_de_reprise.png", _figure_par_essai(
            resultat, dossier / "temps_de_reprise.png",
            lambda x: _edge(x).get("temps_de_reprise_s"), "temps de reprise (s)"))
        faire("octets_wan.png", _figure_par_essai(
            resultat, dossier / "octets_wan.png", _octets_vers_cloud,
            "edge-a → Cloud (Mo par minute de vidéo)", 1e-6))
        faire("decomposition_retard.png",
              figure_decomposition(resultat, dossier / "decomposition_retard.png"))
    if charge:
        faire("charge.png", figure_charge(charge, dossier / "charge.png"))
    if runs:
        faire("backlog.png", figure_backlog(runs, dossier / "backlog.png"))
    return faites


# --- Tout ensemble ---------------------------------------------------------------------------


def produire(analyse: Path, runs: Path | None = None, sortie: Path | None = None) -> dict:
    """Lit les résultats de `analyse/` et écrit tableaux et figures dans `analyse/rapport/`."""
    def lire(nom: str) -> dict | None:
        chemin = analyse / nom
        return json.loads(chemin.read_text()) if chemin.exists() else None
    resultat, charge = lire("complet.json"), lire("charge.json")
    if resultat is None and charge is None:
        raise FileNotFoundError(f"ni complet.json ni charge.json dans {analyse}")
    dossier = sortie or analyse / "rapport"
    dossier.mkdir(parents=True, exist_ok=True)
    liste = tableaux(resultat, charge)
    entete = ["# Tableaux du rapport", "",
              "Produits par `python -m experiments.analyseur sorties` à partir de "
              + ", ".join(n for n, r in (("complet.json", resultat), ("charge.json", charge))
                          if r) + ". Ne pas modifier à la main.", ""]
    if resultat:
        entete.insert(4, f"Essais valides : {resultat.get('valides')} ; invalides : "
                         f"{len(resultat.get('invalides', []))}.\n")
    (dossier / "tableaux.md").write_text("\n".join(entete) + "\n"
                                         + "\n\n".join(t.markdown() for t in liste) + "\n")
    for t in liste:
        t.ecrire_csv(dossier)
    images = figures(resultat, charge, runs, dossier)
    return {"tableaux": [t.nom for t in liste], "figures": images, "dossier": str(dossier)}

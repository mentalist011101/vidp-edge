"""S6-4 — Analyse d'une campagne : WER, CPU, énergie, intervalles et décisions de la règle.

    uv run python spikes/s6-4-modeles-vad/analyser.py \\
        spikes/s6-4-modeles-vad/results/<horodatage> [--machines machines.toml --noeud codespace]

Écrit `analyse/resultats.json` et `analyse/resultats.md` dans le dossier de la campagne ; les
données brutes ne sont pas modifiées. Définitions et règle : README, écrites avant la mesure.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

ICI = Path(__file__).resolve().parent
RACINE = ICI.parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "observability" / "energie"))

TIRAGES = 10_000
GRAINE = 20261223
TOLERANCE_POINTS = 2.0  # points de WER (README, « Règle de décision »)
VIDEO_DECISION = "C1"
BLOC_COMPLET_S = 29.5  # un bloc plus court est le dernier, incomplet : exclu des temps
EDGE_REFERENCE = "small_vad"
EDGE_CANDIDATS = ("tiny_vad", "base_vad")  # du plus léger au plus lourd
VAD = {"Edge (small, faisceau 1)": ("small_vad", "small_sans_vad"),
       "Cloud (large-v3-turbo, faisceau 5)": ("turbo_vad", "turbo_sans_vad")}


# --- Grandeurs d'un passage -----------------------------------------------------------------


def blocs_mesures(resultat: dict) -> list[dict]:
    """Blocs comptés dans les temps : ni le premier (chauffe), ni un dernier incomplet."""
    return [b for b in resultat["blocs"][1:] if b["duree_s"] >= BLOC_COMPLET_S]


def wer_passage(resultat: dict, reference: str) -> float:
    """WER en % de la vidéo entière (tous les blocs, chauffe comprise : le texte est complet)."""
    from experiments.analyseur.utile import wer

    return 100 * wer(reference, " ".join(b["texte"] for b in resultat["blocs"]))


def cpu_par_minute(resultat: dict) -> float:
    """Secondes de CPU par minute d'audio, sur les blocs mesurés."""
    blocs = blocs_mesures(resultat)
    return 60 * sum(b["cpu_s"] for b in blocs) / sum(b["duree_s"] for b in blocs)


def temps_p95(resultat: dict) -> float:
    temps = sorted(b["temps_s"] for b in blocs_mesures(resultat))
    return temps[0] if len(temps) == 1 else statistics.quantiles(temps, n=100,
                                                                   method="inclusive")[94]


def energie_par_minute(resultat: dict, machine: object | None) -> dict[str, float] | None:
    """Joules au-dessus du repos par minute d'audio, selon CCF et Boavizta (README)."""
    if machine is None:
        return None
    import energie

    blocs = blocs_mesures(resultat)
    audio_min = sum(b["duree_s"] for b in blocs) / 60
    sortie = {}
    for modele, puissance in energie.PUISSANCES.items():
        joules = 0.0
        for b in blocs:
            u = min(b["cpu_s"] / (b["temps_s"] * machine.vcpu), 1.0) if b["temps_s"] > 0 else 0.0
            joules += (puissance(machine, u) - puissance(machine, 0.0)) * b["temps_s"]
        sortie[modele] = joules / audio_min
    return sortie


# --- Statistiques ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Resume:
    n: int
    moyenne: float
    mediane: float
    minimum: float
    maximum: float
    bas: float  # intervalle à 95 % de la moyenne, bootstrap sur les passages
    haut: float

    def json(self) -> dict:
        return self.__dict__.copy()


def resumer(valeurs: list[float], tirages: int = TIRAGES, graine: int = GRAINE) -> Resume:
    """Bootstrap par passage entier (D10) : moyenne de n passages tirés avec remise."""
    alea = random.Random(graine)  # noqa: S311 (tirage statistique, pas de sécurité)
    n = len(valeurs)
    moyennes = sorted(statistics.fmean(alea.choices(valeurs, k=n)) for _ in range(tirages))
    return Resume(n, statistics.fmean(valeurs), statistics.median(valeurs), min(valeurs),
                  max(valeurs), moyennes[int(0.025 * tirages)],
                  moyennes[int(0.975 * tirages) - 1])


def difference(a: dict[int, float], b: dict[int, float]) -> Resume:
    """a − b, apparié par passage (les deux configurations du même passage)."""
    communs = sorted(set(a) & set(b))
    return resumer([a[p] - b[p] for p in communs])


# --- Règle de décision ----------------------------------------------------------------------


def decision_vad(d_wer_c1: Resume, d_wer_c6: Resume) -> str:
    """d = WER avec VAD − WER sans VAD, en points."""
    if d_wer_c1.bas > TOLERANCE_POINTS:
        return "VAD retiré : il augmente le WER de C1 de plus de 2 points"
    if d_wer_c1.haut <= TOLERANCE_POINTS:
        if d_wer_c6.bas > TOLERANCE_POINTS:
            return ("VAD gardé ; dégradation sur C6 (plus de 2 points) rapportée")
        return "VAD gardé : pas de hausse du WER de C1 au-delà de 2 points"
    return "non concluant : VAD gardé (réglage actuel)"


def decision_edge(d_wer: dict[str, dict[str, Resume]], d_cpu: dict[str, Resume]) -> str:
    """Le plus léger des candidats qui passe, sinon small (README)."""
    passent, incertains = [], []
    for c in EDGE_CANDIDATS:
        c1, c6 = d_wer[c][VIDEO_DECISION], d_wer[c]["C6"]
        plus_leger = d_cpu[c].haut < 0
        if c1.haut <= TOLERANCE_POINTS and c6.bas <= TOLERANCE_POINTS and plus_leger:
            passent.append(c)
        elif c1.bas <= TOLERANCE_POINTS < c1.haut:
            incertains.append(c)
    if passent:
        return f"{passent[0]} retenu pour le brouillon de l'Edge (à la place de small)"
    if incertains:
        return (f"non concluant ({', '.join(incertains)}) : small gardé (réglage actuel)")
    return "small gardé : aucun modèle plus léger ne tient la tolérance de 2 points"


# --- Analyse d'un dossier -------------------------------------------------------------------


def lire(dossier: Path) -> dict[str, dict[str, dict[int, dict]]]:
    """config → vidéo → passage → résultat brut."""
    donnees: dict = {}
    for f in sorted(dossier.glob("p*/*/*.json")):
        passage, video, config = int(f.parts[-3][1:]), f.parts[-2], f.stem
        donnees.setdefault(config, {}).setdefault(video, {})[passage] = json.loads(f.read_text())
    return donnees


def analyser(dossier: Path, machine: object | None = None,
             references: dict[str, str] | None = None) -> dict:
    if references is None:
        from experiments.analyseur.utile import references as charger

        references = charger()
    donnees = lire(dossier)
    grandeurs: dict = {}  # config → vidéo → nom → passage → valeur
    for config, videos in donnees.items():
        for video, passages in videos.items():
            g = grandeurs.setdefault(config, {}).setdefault(video, {})
            g["wer"] = {p: wer_passage(r, references[video]) for p, r in passages.items()}
            g["cpu_par_min"] = {p: cpu_par_minute(r) for p, r in passages.items()}
            g["temps_p95"] = {p: temps_p95(r) for p, r in passages.items()}
            g["memoire_mo"] = {p: r["memoire_max_mo"] for p, r in passages.items()}
            if machine is not None:
                for modele in ("ccf", "boavizta"):
                    g[f"energie_{modele}_j_par_min"] = {
                        p: energie_par_minute(r, machine)[modele] for p, r in passages.items()}

    resumes = {c: {v: {n: resumer(list(s.values())).json() for n, s in g.items()}
                   for v, g in vs.items()} for c, vs in grandeurs.items()}

    def d(a: str, b: str, video: str, nom: str) -> Resume:
        return difference(grandeurs[a][video][nom], grandeurs[b][video][nom])

    vad = {}
    for role, (avec, sans) in VAD.items():
        dw = {v: d(avec, sans, v, "wer") for v in ("C1", "C6")}
        vad[role] = {"d_wer": {v: r.json() for v, r in dw.items()},
                     "d_cpu_par_min": {v: d(avec, sans, v, "cpu_par_min").json()
                                       for v in ("C1", "C6")},
                     "decision": decision_vad(dw["C1"], dw["C6"])}
        if machine is not None:
            for modele in ("ccf", "boavizta"):
                nom = f"energie_{modele}_j_par_min"
                vad[role][f"d_{nom}"] = {v: d(avec, sans, v, nom).json() for v in ("C1", "C6")}

    d_wer = {c: {v: d(c, EDGE_REFERENCE, v, "wer") for v in ("C1", "C6")} for c in EDGE_CANDIDATS}
    d_cpu = {c: d(c, EDGE_REFERENCE, VIDEO_DECISION, "cpu_par_min") for c in EDGE_CANDIDATS}
    edge = {"d_wer": {c: {v: r.json() for v, r in dv.items()} for c, dv in d_wer.items()},
            "d_cpu_par_min_c1": {c: r.json() for c, r in d_cpu.items()},
            "decision": decision_edge(d_wer, d_cpu)}
    cloud = {"d_wer_turbo_moins_medium": {v: d("turbo_vad", "medium_vad", v, "wer").json()
                                          for v in ("C1", "C6")},
             "decision": "rapport seulement : large-v3-turbo déjà retenu par S0-1 ter"}
    return {"resumes": resumes, "vad": vad, "taille_edge": edge, "cloud": cloud,
            "tirages": TIRAGES, "graine": GRAINE, "energie": machine is not None}


def _ligne(r: dict, unite: str = "") -> str:
    return (f"{r['moyenne']:.1f}{unite} [{r['bas']:.1f} ; {r['haut']:.1f}] "
            f"(médiane {r['mediane']:.1f}, min {r['minimum']:.1f}, max {r['maximum']:.1f})")


def markdown(a: dict) -> str:
    lignes = ["# S6-4 — Résultats", "",
              f"Moyenne sur les passages, intervalle à 95 % par bootstrap sur les passages "
              f"({a['tirages']} tirages, graine {a['graine']}).", "",
              "| Configuration | Vidéo | WER (%) | CPU (s / min d'audio) | p95 d'un bloc (s) "
              "| Mémoire max (Mo) |", "|---|---|---|---|---|---|"]
    for c, vs in sorted(a["resumes"].items()):
        for v, g in sorted(vs.items()):
            lignes.append(f"| {c} | {v} | {_ligne(g['wer'])} | {_ligne(g['cpu_par_min'])} "
                          f"| {_ligne(g['temps_p95'])} | {g['memoire_mo']['maximum']:.0f} |")
    lignes += ["", "## Décisions (règle du README, appliquée sans changement)", ""]
    for role, r in a["vad"].items():
        lignes += [f"**VAD, {role}** : {r['decision']}.",
                   f"- Δ WER (avec − sans), C1 : {_ligne(r['d_wer']['C1'], ' pt')} ; "
                   f"C6 : {_ligne(r['d_wer']['C6'], ' pt')}",
                   f"- Δ CPU (avec − sans), C1 : {_ligne(r['d_cpu_par_min']['C1'], ' s')}"]
        for modele in ("ccf", "boavizta"):
            cle = f"d_energie_{modele}_j_par_min"
            if cle in r:
                lignes.append(f"- Δ énergie {modele} (J / min d'audio), C1 : "
                              f"{_ligne(r[cle]['C1'])}")
        lignes.append("")
    e = a["taille_edge"]
    lignes += [f"**Taille du modèle de l'Edge** : {e['decision']}."]
    for c, dv in e["d_wer"].items():
        lignes.append(f"- {c} − small : Δ WER C1 {_ligne(dv['C1'], ' pt')} ; C6 "
                      f"{_ligne(dv['C6'], ' pt')} ; Δ CPU C1 "
                      f"{_ligne(e['d_cpu_par_min_c1'][c], ' s')}")
    c = a["cloud"]
    lignes += ["", f"**Cloud** : {c['decision']}.",
               f"- turbo − medium : Δ WER C1 {_ligne(c['d_wer_turbo_moins_medium']['C1'], ' pt')}"
               f" ; C6 {_ligne(c['d_wer_turbo_moins_medium']['C6'], ' pt')}"]
    if not a["energie"]:
        lignes += ["", "Énergie non calculée : pas de description de la machine (--machines)."]
    return "\n".join(lignes) + "\n"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("dossier", type=Path)
    p.add_argument("--machines", type=Path, help="TOML de energie.py (machine de la mesure)")
    p.add_argument("--noeud", help="table de la machine dans ce TOML")
    args = p.parse_args()
    machine = None
    if args.machines:
        import energie

        machine = energie.lire_machines(args.machines)[args.noeud]
    a = analyser(args.dossier, machine)
    sortie = args.dossier / "analyse"
    sortie.mkdir(exist_ok=True)
    (sortie / "resultats.json").write_text(json.dumps(a, indent=1, ensure_ascii=False) + "\n")
    (sortie / "resultats.md").write_text(markdown(a))
    print(markdown(a))


if __name__ == "__main__":
    main()

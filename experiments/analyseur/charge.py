"""Test de charge du Cloud à deux flux (T5, #221) : lecture des essais, grandeurs, règles A et B.

Définitions et règles : PROTOCOLE.md, section « Test de charge du Cloud à deux flux », écrite le
2026-12-23 avant toute mesure (#229). Ce module ne fait que les appliquer.

Dossier d'un essai : `experiments/runs/<AAAAMMJJ>T<hhmmss>Z_charge-<1F|2F>_p<paire>/`. Fichiers
lus (les autres sont ignorés) :

- `plan.json` : `{"test": "charge", "configuration": "1F" | "2F", "paire": 1…5}` ;
- `phases.json` : `{"phases": {"chauffe": ["…Z", "…Z"], "charge": […], "vol": […]}}` ; seule
  la phase `charge` (20 min) est mesurée ;
- `injecteur.csv` : une ligne par appel de l'injecteur, sur l'horloge de `edge-a`. Colonnes :
  - `cle` : clé d'envoi du contrat (`edge-a/<video>/<n>/<variante>`) ;
  - `flux` : `C1` ou `C6` ;
  - `variante` : `video`, `st`, `360p`, `opus` ou `480p` ;
  - `prevu` : instant prévu par le calendrier ;
  - `debut`, `fin` : début et fin de l'appel `PUT` (ISO 8601 UTC, « Z », à la milliseconde) ;
  - `statut` : code HTTP, vide si l'appel n'a pas abouti ;
- `cloud/videos.csv`, `cloud/segments.csv`, `cloud/travaux.csv` : tables du Cloud, comme pour
  les essais de la campagne ;
- `metriques/<nom>.json` : exports Prometheus (`metriques.REQUETES`) ;
- `INVALIDE` : présent si l'essai est invalide.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from experiments.analyseur import metriques as m
from experiments.analyseur import stats as st
from experiments.analyseur.essai import _csv, instant

CONFIGURATIONS = ("1F", "2F")
FLUX_DECISION = "C1"  # C1 décide, C6 est rapportée en 2F
VARIANTES_SEGMENT = ("360p", "480p")
VARIANTE_DECISION = "360p"  # le 480p est rapporté à côté, sans décider
RETARD_CALENDRIER_MAX_S = 1.0  # au-delà, la charge n'est plus celle prévue : essai invalide
VCPU_CLOUD = 2  # VM du Cloud (D12), pour la capacité extrapolée de la règle A
MARGE_MIN_S = 1.0  # marge de non-dégradation de B : max(1 s ; 10 % de la valeur en 1F)
MARGE_PART = 0.10
RETRANSCRIPTION = "retranscription"
STATS = {"p50": st.percentile(50), "p95": st.percentile(95), "p99": st.percentile(99)}


def est_essai_de_charge(dossier: Path) -> bool:
    """Vrai pour un dossier du test de charge (le reste de l'analyseur les ignore)."""
    plan = dossier / "plan.json"
    return plan.exists() and json.loads(plan.read_text()).get("test") == "charge"


@dataclass
class EssaiCharge:
    """Un essai du test de charge lu sur le disque ; instants en secondes epoch (UTC)."""

    dossier: Path
    configuration: str
    paire: int
    phases: dict[str, tuple[float, float]]
    envois: list[dict]
    cloud: dict[str, list[dict]]
    metriques: dict[str, dict]
    invalide: str | None = None
    plan: dict = field(default_factory=dict)

    @property
    def nom(self) -> str:
        return self.dossier.name

    @property
    def charge(self) -> tuple[float, float]:
        return self.phases["charge"]

    @property
    def minutes(self) -> float:
        debut, fin = self.charge
        return (fin - debut) / 60


def _instant(texte: str | None) -> float | None:
    return instant(texte) if texte and texte.strip() else None


def lire(dossier: Path) -> EssaiCharge:
    """Lit un essai ; lève ValueError si `plan.json` ou la phase `charge` manque ou est faux."""
    plan = json.loads((dossier / "plan.json").read_text())
    if plan.get("test") != "charge" or plan.get("configuration") not in CONFIGURATIONS:
        raise ValueError(f"{dossier.name} : plan.json n'est pas celui d'un essai de charge")
    brut = json.loads((dossier / "phases.json").read_text())
    phases = {nom: (instant(d), instant(f)) for nom, (d, f) in brut["phases"].items()}
    if "charge" not in phases:
        raise ValueError(f"{dossier.name} : phase « charge » absente")
    envois = [{**r, "prevu": _instant(r.get("prevu")), "debut": _instant(r.get("debut")),
               "fin": _instant(r.get("fin"))} for r in _csv(dossier / "injecteur.csv")]
    invalide = dossier / "INVALIDE"
    return EssaiCharge(
        dossier=dossier, configuration=plan["configuration"], paire=int(plan["paire"]),
        phases=phases, envois=envois,
        cloud={t: _csv(dossier / "cloud" / f"{t}.csv") for t in ("videos", "segments",
                                                                  "travaux")},
        metriques={p.stem: json.loads(p.read_text())
                   for p in sorted((dossier / "metriques").glob("*.json"))},
        invalide=(invalide.read_text().strip() or "sans raison") if invalide.exists() else None,
        plan=plan)


# --- Grandeurs par essai -------------------------------------------------------------------


def retard_calendrier_max(essai: EssaiCharge) -> float:
    """Plus grand retard d'un départ sur le calendrier de l'injecteur (s), toutes phases."""
    retards = [e["debut"] - e["prevu"] for e in essai.envois
               if e["debut"] is not None and e["prevu"] is not None]
    return max(retards, default=0.0)


def raison_invalide(essai: EssaiCharge) -> str | None:
    """Raison d'invalidité : fichier `INVALIDE`, ou envoi parti plus de 1 s en retard."""
    if essai.invalide:
        return essai.invalide
    retard = retard_calendrier_max(essai)
    if retard > RETARD_CALENDRIER_MAX_S:
        return f"envoi parti {retard:.3f} s après le calendrier (> {RETARD_CALENDRIER_MAX_S} s)"
    return None


def _retranscriptions(essai: EssaiCharge) -> list[dict]:
    return [{"cree": _instant(t.get("cree")), "pris": _instant(t.get("pris")),
             "fini": _instant(t.get("fini"))}
            for t in essai.cloud["travaux"] if t.get("type") == RETRANSCRIPTION]


def file_par_seconde(essai: EssaiCharge) -> tuple[np.ndarray, np.ndarray]:
    """Travaux de retranscription en attente à chaque seconde de la charge, reconstruits depuis
    `cree` et `pris` : créés avant t, et pas encore pris à t."""
    debut, fin = essai.charge
    t = np.arange(debut, fin, 1.0)
    travaux = _retranscriptions(essai)
    crees = np.sort([x["cree"] for x in travaux if x["cree"] is not None])
    pris = np.sort([x["pris"] for x in travaux if x["pris"] is not None])
    attente = np.searchsorted(crees, t, side="right") - np.searchsorted(pris, t, side="right")
    return t, attente.astype(float)


def pente_file(essai: EssaiCharge) -> float:
    """Pente de la file sur la charge, par moindres carrés, en blocs par minute."""
    t, attente = file_par_seconde(essai)
    return st.pente(t, attente) * 60


def debit(essai: EssaiCharge) -> dict[str, float]:
    """Débit D (travaux finis dans la charge, par minute), arrivées par minute et médiane de
    `fini − pris` de ces travaux finis (s)."""
    debut, fin = essai.charge
    travaux = _retranscriptions(essai)
    finis = [x for x in travaux if x["fini"] is not None and debut <= x["fini"] < fin]
    arrives = [x for x in travaux if x["cree"] is not None and debut <= x["cree"] < fin]
    calcul = [x["fini"] - x["pris"] for x in finis if x["pris"] is not None]
    return {"debit_par_min": len(finis) / essai.minutes,
            "arrivees_par_min": len(arrives) / essai.minutes,
            "calcul_median_s": float(np.median(calcul)) if calcul else math.nan}


def _dans_la_charge(essai: EssaiCharge, flux: str, variante: str) -> list[dict]:
    debut, fin = essai.charge
    return [e for e in essai.envois if e["flux"] == flux and e["variante"] == variante
            and e["debut"] is not None and debut <= e["debut"] < fin]


def durees_envoi(essai: EssaiCharge, flux: str, variante: str) -> np.ndarray:
    """Fin − début des appels de la charge qui ont abouti (s), pour un flux et une variante."""
    return np.array([e["fin"] - e["debut"] for e in _dans_la_charge(essai, flux, variante)
                     if e["fin"] is not None and (e.get("statut") or "").startswith("2")])


def delais_inscription(essai: EssaiCharge, flux: str, variante: str) -> np.ndarray:
    """`recu` du Cloud − début de l'appel (s), pour les segments envoyés pendant la charge.
    Deux horloges : à lire avec l'incertitude d'horloge de l'essai."""
    ids = {r["id"]: f"{r['node']}/{r['video']}" for r in essai.cloud["videos"]}
    recus = {f"{ids.get(s['video_id'], '?')}/{s['numero']}/{s['variante']}": instant(s["recu"])
             for s in essai.cloud["segments"]}
    return np.array([recus[e["cle"]] - e["debut"]
                     for e in _dans_la_charge(essai, flux, variante) if e["cle"] in recus])


def incertitude_horloge(essai: EssaiCharge) -> float | None:
    """Incertitude d'horloge Edge–Cloud maximale sur la charge (s), si elle est exportée."""
    valeurs = [m.maximum(s.entre(*essai.charge)) for s in m.series(essai, "incertitude_horloge")]
    valeurs = [v for v in valeurs if not math.isnan(v)]
    return max(valeurs) if valeurs else None


def ressources(essai: EssaiCharge) -> dict[str, dict[str, dict]]:
    """CPU et mémoire sur la charge, par conteneur et pour la machine (point 6)."""
    calcul = {"max": np.max, "mediane": np.median, "moyenne": np.mean,
              "p95": lambda x: np.percentile(x, 95)}
    sortie: dict[str, dict[str, dict]] = {}
    for nom, stats in (("cpu_machine", ("moyenne", "p95")), ("cpu_conteneur", ("moyenne", "p95")),
                       ("wss_conteneur", ("max", "mediane")),
                       ("memoire_machine", ("max", "mediane"))):
        for s in m.series(essai, nom):
            x = s.entre(*essai.charge)
            x = x[~np.isnan(x)]
            if x.size:
                cle = "/".join(v for v in (s.label("node"), s.label("name")) if v) or "?"
                sortie.setdefault(nom, {})[cle] = {k: float(calcul[k](x)) for k in stats}
    return sortie


def arrets_memoire(essai: EssaiCharge) -> dict[str, float]:
    """Conteneurs arrêtés faute de mémoire pendant l'essai (hausse du compteur de cAdvisor)."""
    debut = essai.phases.get("chauffe", essai.charge)[0]
    fin = essai.phases.get("vol", essai.charge)[1]
    sortie = {}
    for s in m.series(essai, "oom_conteneur"):
        hausse = m.hausse(s.entre(debut, fin + m.PAS_S))
        if hausse > 0:
            sortie["/".join(v for v in (s.label("node"), s.label("name")) if v) or "?"] = hausse
    return sortie


def flux_de(essai: EssaiCharge) -> tuple[str, ...]:
    return ("C1",) if essai.configuration == "1F" else ("C1", "C6")


def par_essai(essai: EssaiCharge) -> dict:
    """Grandeurs d'un essai valide (ligne du tableau des essais)."""
    def resume(x: np.ndarray) -> dict:
        return {"n": int(x.size), **{k: f(x) for k, f in STATS.items()}}
    return {
        "essai": essai.nom, "configuration": essai.configuration, "paire": essai.paire,
        "pente_file_par_min": pente_file(essai), **debit(essai),
        "retard_calendrier_max_s": retard_calendrier_max(essai),
        "envoi_s": {f"{f}/{v}": resume(durees_envoi(essai, f, v))
                    for f in flux_de(essai) for v in VARIANTES_SEGMENT},
        "inscription_s": {f"{f}/{v}": resume(delais_inscription(essai, f, v))
                          for f in flux_de(essai) for v in VARIANTES_SEGMENT},
        "incertitude_horloge_s": incertitude_horloge(essai),
        "ressources": ressources(essai), "arrets_memoire": arrets_memoire(essai),
    }


# --- Règles de décision --------------------------------------------------------------------


def regle_a(essais: list[EssaiCharge], configuration: str, tirages: int = st.TIRAGES) -> dict:
    """La file tient-elle ? Stable si l'IC à 95 % (bootstrap par essai) de la pente moyenne
    contient 0 ou est négatif. Si elle ne tient pas : capacité extrapolée linéairement,
    2 vCPU × (blocs arrivés par minute / D)."""
    choisis = [e for e in essais if e.configuration == configuration]
    pentes = [pente_file(e) for e in choisis]
    r = st.bootstrap([np.array([p]) for p in pentes], lambda x: float(np.mean(x)), tirages)
    debits = [debit(e) for e in choisis]
    d = float(np.mean([x["debit_par_min"] for x in debits])) if debits else math.nan
    arrivees = float(np.mean([x["arrivees_par_min"] for x in debits])) if debits else math.nan
    stable = bool(pentes) and r.bas <= 0
    return {"configuration": configuration, "essais": len(choisis),
            "pente_par_min": r.ligne(), "stable": stable,
            "debit_par_min": d, "arrivees_par_min": arrivees,
            "vcpu_extrapoles": (None if stable or not d else VCPU_CLOUD * arrivees / d),
            "extrapolation": "linéaire, déclarée comme telle (protocole, règle A)"}


def verdict_b(difference: st.Difference, marge: float) -> str:
    """« protégée » : IC sous la marge ; « dégradée » : IC au-dessus ; sinon « non concluant »
    (IC qui contient la marge, ou incalculable)."""
    if math.isnan(difference.bas):
        return "non concluant"
    if difference.haut < marge:
        return "protégée"
    if difference.bas > marge:
        return "dégradée"
    return "non concluant"


def _par_paire(essais: list[EssaiCharge], configuration: str,
               variante: str) -> dict[int, np.ndarray]:
    sortie: dict[int, list[np.ndarray]] = defaultdict(list)
    for e in essais:
        if e.configuration == configuration:
            sortie[e.paire].append(durees_envoi(e, FLUX_DECISION, variante))
    return {k: np.concatenate(v) for k, v in sortie.items()}


def regle_b(essais: list[EssaiCharge], variante: str = VARIANTE_DECISION,
            tirages: int = st.TIRAGES) -> dict:
    """La vidéo est-elle protégée ? p95 de la durée d'envoi d'un segment de C1, 2F − 1F, par
    bootstrap par paire. Marge : max(1 s ; 10 % du p95 en 1F)."""
    un, deux = _par_paire(essais, "1F", variante), _par_paire(essais, "2F", variante)
    p95 = st.percentile(95)
    p95_1f = p95(np.concatenate(list(un.values()))) if un else math.nan
    marge = max(MARGE_MIN_S, MARGE_PART * p95_1f) if not math.isnan(p95_1f) else MARGE_MIN_S
    diff = st.difference_par_bloc(deux, un, p95, tirages)
    return {"variante": variante, "flux": FLUX_DECISION, "p95_1F_s": p95_1f, "marge_s": marge,
            "difference_2F_moins_1F": diff.ligne(), "verdict": verdict_b(diff, marge),
            "decide": variante == VARIANTE_DECISION}


def resumes(essais: list[EssaiCharge], tirages: int = st.TIRAGES) -> dict:
    """Par configuration : durées d'envoi et délais d'inscription (p50, p95, p99 avec leur IC
    par essai entier), débit et médiane de calcul."""
    sortie: dict[str, dict] = {}
    for conf in CONFIGURATIONS:
        choisis = [e for e in essais if e.configuration == conf]
        if not choisis:
            continue
        bloc: dict[str, dict] = {"envoi_s": {}, "inscription_s": {}}
        for f in ("C1", "C6") if conf == "2F" else ("C1",):
            for v in VARIANTES_SEGMENT:
                for nom, calcul in (("envoi_s", durees_envoi),
                                    ("inscription_s", delais_inscription)):
                    x = [calcul(e, f, v) for e in choisis]
                    bloc[nom][f"{f}/{v}"] = {k: st.bootstrap(x, s, tirages).ligne()
                                             for k, s in STATS.items()}
        debits = [debit(e) for e in choisis]
        bloc["debit"] = {k: st.bootstrap([np.array([d[k]]) for d in debits],
                                         lambda x: float(np.mean(x)), tirages).ligne()
                         for k in ("debit_par_min", "arrivees_par_min", "calcul_median_s")}
        sortie[conf] = bloc
    return sortie


def charger(runs: Path) -> tuple[list[EssaiCharge], list[dict]]:
    """Essais de charge valides (triés par nom) et invalides avec leur raison."""
    valides, invalides = [], []
    for dossier in sorted(p for p in runs.iterdir() if est_essai_de_charge(p)):
        essai = lire(dossier)
        raison = raison_invalide(essai)
        if raison:
            invalides.append({"essai": essai.nom, "raison": raison})
        else:
            valides.append(essai)
    return valides, invalides


def analyser(runs: Path, tirages: int = st.TIRAGES) -> dict:
    """Résultat complet du test de charge : règles A et B, résumés, essais, mémoire."""
    essais, invalides = charger(runs)
    lignes = [par_essai(e) for e in essais]
    oom_2f = sorted({c for ligne in lignes if ligne["configuration"] == "2F"
                     for c in ligne["arrets_memoire"]})
    return {
        "test": "charge", "valides": len(essais), "invalides": invalides,
        "paires_completes": sorted({e.paire for e in essais if e.configuration == "1F"}
                                   & {e.paire for e in essais if e.configuration == "2F"}),
        "regle_a": {c: regle_a(essais, c, tirages) for c in CONFIGURATIONS},
        "regle_b": regle_b(essais, VARIANTE_DECISION, tirages),
        "regle_b_480p_rapporte": regle_b(essais, "480p", tirages),
        "resumes": resumes(essais, tirages),
        "memoire": {"arrets_2F": oom_2f,
                    "recommandation": ("Cloud de 6 Go pour la démo à deux Edge, si les machines "
                                       "fournies le permettent (#58)") if oom_2f else None},
        "essais": lignes,
    }


def texte(resultat: dict) -> str:
    """Résumé lisible des règles A et B."""
    lignes = [f"Test de charge : {resultat['valides']} essais valides, "
              f"{len(resultat['invalides'])} invalides ; paires complètes "
              f"{resultat['paires_completes']}"]
    for conf, a in resultat["regle_a"].items():
        p = a["pente_par_min"]
        etat = "stable" if a["stable"] else "instable"
        lignes.append(f"A {conf} : pente {p['valeur']:.2f} blocs/min [{p['ic95_bas']:.2f} ; "
                      f"{p['ic95_haut']:.2f}] → {etat}"
                      + (f" ; {a['vcpu_extrapoles']:.1f} vCPU extrapolés"
                         if a["vcpu_extrapoles"] else ""))
    for cle in ("regle_b", "regle_b_480p_rapporte"):
        b = resultat[cle]
        d = b["difference_2F_moins_1F"]
        role = "décide" if b["decide"] else "rapporté"
        lignes.append(f"B {b['flux']}/{b['variante']} ({role}) : p95 2F − 1F = "
                      f"{d['difference']:.2f} s [{d['ic95_bas']:.2f} ; {d['ic95_haut']:.2f}], "
                      f"marge {b['marge_s']:.2f} s → {b['verdict']}")
    if resultat["memoire"]["arrets_2F"]:
        lignes.append(f"Arrêts faute de mémoire en 2F : {resultat['memoire']['arrets_2F']}")
    return "\n".join(lignes)

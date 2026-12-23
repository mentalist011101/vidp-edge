"""Énergie selon SCI (ISO/IEC 21031:2024) : E par résultat utile, avec deux modèles (D8, S4-4).

Dans une VM, l'énergie ne se mesure pas (pas de RAPL) : on l'estime à partir de l'utilisation du
CPU, avec deux modèles reconnus, et on présente les deux (encadrement, D8) :

- **Cloud Carbon Footprint** (CCF), linéaire : par vCPU, P = min + u × (max − min), coefficients
  SPECpower par microarchitecture ; mémoire 0,392 W par Go.
- **Boavizta**, non linéaire : puissance du processeur physique P(x) = a·ln(b·(x + c)) + d, x en %
  de charge, paramètres ajustés par Boavizta sur le TDP du processeur, puis part de la VM =
  vCPU / fils d'exécution du processeur ; mémoire : modèle RAM de Boavizta.

Les coefficients sont recopiés des sources, versions figées (voir SOURCES). Les paramètres a, b,
c, d de Boavizta viennent de leur propre code (`profil_boavizta.py`), pas d'un ajustement maison.

Énergie d'une machine = Σ P(u(t)) × pas ; part d'un conteneur = sa part du CPU utilisé à chaque
pas ; le reste (repos, processus hors conteneurs) est compté à part. Périmètre de E/R : les
machines Edge et Cloud ; la machine d'observation est calculée mais exclue (PROTOCOLE.md).

    uv run python observability/energie/energie.py collecter --prometheus http://localhost:9090 \\
        --debut 2026-12-23T08:00:00Z --fin 2026-12-23T08:30:00Z -o cpu.json
    uv run python observability/energie/energie.py calculer \\
        --machines observability/energie/machines.exemple.toml --cpu cpu.json --resultats 1200
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tomllib
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

SOURCES = {
    "ccf": "cloud-carbon-footprint@f584c549ee358d5980d36513267d007ecd3ee716, "
           "packages/aws/src/domain/AwsFootprintEstimationConstants.ts",
    "boavizta": "boaviztapi 3.0.0 (Boavizta/boaviztapi@33ece6bc440961a4f5ccb58f14f84bc93b322821), "
                "models/consumption_profile/consumption_profile.py",
}

# CCF : watts par vCPU au repos (min) et à pleine charge (max), par microarchitecture (SPECpower).
CCF_VCPU_W: dict[str, tuple[float, float]] = {
    "moyenne": (0.74, 3.5),  # MIN_WATTS_AVG, MAX_WATTS_AVG : processeur inconnu
    "Broadwell": (0.71, 3.69),
    "Cascade Lake": (0.69, 4.06),
    "Coffee Lake": (1.14, 5.42),
    "EPYC 1st Gen": (0.85, 2.6),
    "EPYC 2nd Gen": (0.47, 1.69),
    "EPYC 3rd Gen": (0.46, 1.96),
    "EPYC 4th Gen": (0.74, 2.28),
    "Emerald Rapids": (0.81, 4.48),
    "Granite Rapids": (0.58, 2.53),
    "Haswell": (1.86, 5.6),
    "Ice Lake": (0.77, 3.76),
    "Ivy Bridge": (1.71, 5.56),
    "Sandy Bridge": (2.21, 8.63),
    "Sapphire Rapids": (1.04, 4.16),
    "Skylake": (0.61, 4.1),
}
CCF_MEMOIRE_W_PAR_GO = 0.392  # MEMORY_COEFFICIENT : 0,000392 kWh par Go et par heure

# Boavizta, mémoire (RAMConsumptionProfileModel) : P = (base + par_go × capacité) ×
# (repos + (1 − repos) × charge). Barrette DDR4 typique de 32 Go, dont la VM a sa part.
BOAVIZTA_RAM_BASE_W = 3.0
BOAVIZTA_RAM_W_PAR_GO = 0.055
BOAVIZTA_RAM_REPOS = 0.7
BOAVIZTA_RAM_BARRETTE_GO = 32  # typical_dimm_capacity["DDR4"]
BOAVIZTA_PUISSANCE_MIN_W = 0.0  # max(P, MIN_POWER) côté Boavizta : une puissance n'est pas < 0

ROLES_PERIMETRE = ("edge", "cloud")  # observation : coût de la mesure, hors E/R
MODELES = ("ccf", "boavizta")


@dataclass(frozen=True)
class Machine:
    """Une VM : ce que les modèles ont besoin de savoir, avec la source de chaque valeur."""

    nom: str
    role: str
    vcpu: int
    memoire_go: float
    ccf_architecture: str
    boavizta: dict[str, float]  # a, b, c, d (puissance du processeur physique, x en %)
    fils_cpu_physique: int
    sources: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.role not in (*ROLES_PERIMETRE, "observation"):
            raise ValueError(f"{self.nom} : rôle inconnu {self.role!r}")
        if self.ccf_architecture not in CCF_VCPU_W:
            raise ValueError(f"{self.nom} : microarchitecture CCF inconnue "
                             f"{self.ccf_architecture!r} ({', '.join(CCF_VCPU_W)})")
        if set(self.boavizta) != {"a", "b", "c", "d"}:
            raise ValueError(f"{self.nom} : paramètres Boavizta a, b, c, d attendus")
        if not 0 < self.vcpu <= self.fils_cpu_physique:
            raise ValueError(f"{self.nom} : vcpu doit être entre 1 et fils_cpu_physique")


def puissance_ccf(m: Machine, u: float) -> float:
    """Watts de la VM selon CCF, u = utilisation du CPU de la VM entre 0 et 1."""
    w_min, w_max = CCF_VCPU_W[m.ccf_architecture]
    return m.vcpu * (w_min + u * (w_max - w_min)) + m.memoire_go * CCF_MEMOIRE_W_PAR_GO


def puissance_boavizta(m: Machine, u: float) -> float:
    """Watts de la VM selon Boavizta : processeur physique chargé à u, part de la VM par vCPU."""
    p = m.boavizta
    cpu = max(p["a"] * math.log(p["b"] * (100 * u + p["c"])) + p["d"], BOAVIZTA_PUISSANCE_MIN_W)
    barrette = BOAVIZTA_RAM_BASE_W + BOAVIZTA_RAM_W_PAR_GO * BOAVIZTA_RAM_BARRETTE_GO
    ram = barrette * (m.memoire_go / BOAVIZTA_RAM_BARRETTE_GO) * (
        BOAVIZTA_RAM_REPOS + (1 - BOAVIZTA_RAM_REPOS) * u)
    return cpu * m.vcpu / m.fils_cpu_physique + ram


PUISSANCES = {"ccf": puissance_ccf, "boavizta": puissance_boavizta}


def lire_machines(chemin: Path) -> dict[str, Machine]:
    """Fichier TOML : une table [machines.<nœud>] par VM (voir machines.exemple.toml)."""
    donnees = tomllib.loads(chemin.read_text())
    return {nom: Machine(nom=nom, **valeurs) for nom, valeurs in donnees["machines"].items()}


# --- Collecte dans Prometheus ---------------------------------------------------------------

REQUETE_UTILISATION = '1 - avg by (node) (rate(node_cpu_seconds_total{{mode="idle"}}[{f}]))'
REQUETE_CONTENEURS = ('sum by (node, name) '
                      '(rate(container_cpu_usage_seconds_total{{name!=""}}[{f}]))')


def _instant(texte: str) -> float:
    return datetime.fromisoformat(texte.replace("Z", "+00:00")).astimezone(UTC).timestamp()


def _query_range(url: str, requete: str, debut: float, fin: float, pas_s: int) -> list[dict]:
    parametres = urllib.parse.urlencode(
        {"query": requete, "start": debut, "end": fin, "step": pas_s})
    with urllib.request.urlopen(f"{url}/api/v1/query_range?{parametres}",  # noqa: S310
                                timeout=60) as r:
        reponse = json.load(r)
    if reponse.get("status") != "success":
        raise RuntimeError(f"Prometheus : {reponse}")
    return reponse["data"]["result"]


def series_depuis_prometheus(utilisation: list[dict], conteneurs: list[dict], debut: float,
                             fin: float, pas_s: int) -> dict:
    """Résultats bruts de query_range → séries alignées sur une grille, None là où il manque."""
    grille = [debut + i * pas_s for i in range(int((fin - debut) // pas_s) + 1)]
    index = {round(t, 3): i for i, t in enumerate(grille)}

    def aligner(valeurs: list) -> list[float | None]:
        serie: list[float | None] = [None] * len(grille)
        for t, v in valeurs:
            i = index.get(round(float(t), 3))
            if i is not None and v not in ("NaN", "+Inf", "-Inf"):
                serie[i] = float(v)
        return serie

    noeuds: dict[str, dict] = {}
    for r in utilisation:
        noeud = r["metric"].get("node", "inconnu")
        noeuds.setdefault(noeud, {"conteneurs": {}})["utilisation"] = aligner(r["values"])
    for r in conteneurs:
        noeud = r["metric"].get("node", "inconnu")
        noeuds.setdefault(noeud, {"conteneurs": {}})["conteneurs"][r["metric"]["name"]] = \
            aligner(r["values"])
    return {"debut": debut, "fin": fin, "pas_s": pas_s, "t": grille, "noeuds": noeuds}


def collecter(url: str, debut: str, fin: str, pas_s: int = 15, fenetre: str = "1m") -> dict:
    """Utilisation du CPU par machine (node_exporter), cœurs utilisés par conteneur (cAdvisor)."""
    d, f = _instant(debut), _instant(fin)
    series = series_depuis_prometheus(
        _query_range(url, REQUETE_UTILISATION.format(f=fenetre), d, f, pas_s),
        _query_range(url, REQUETE_CONTENEURS.format(f=fenetre), d, f, pas_s), d, f, pas_s)
    series["requetes"] = {"utilisation": REQUETE_UTILISATION.format(f=fenetre),
                          "conteneurs": REQUETE_CONTENEURS.format(f=fenetre)}
    return series


# --- Calcul ---------------------------------------------------------------------------------

def energie_machine(m: Machine, noeud: dict, pas_s: float, modele: str) -> dict:
    """Wh de la machine, répartis entre conteneurs selon leur part du CPU utilisé à chaque pas."""
    puissance = PUISSANCES[modele]
    utilisation = noeud.get("utilisation", [])
    conteneurs = noeud.get("conteneurs", {})
    total = 0.0
    parts = dict.fromkeys(conteneurs, 0.0)
    manquants = 0
    for i, u in enumerate(utilisation):
        if u is None:
            manquants += 1
            continue
        u = min(max(u, 0.0), 1.0)
        joules = puissance(m, u) * pas_s
        total += joules
        utilises = {c: max(s[i] or 0.0, 0.0) for c, s in conteneurs.items() if i < len(s)}
        # Cœurs utilisés par la machine ; si cAdvisor en compte un peu plus (échantillonnage),
        # on normalise pour ne jamais attribuer plus que l'énergie de la machine.
        coeurs = max(u * m.vcpu, sum(utilises.values()))
        if coeurs > 0:
            for c, v in utilises.items():
                parts[c] += joules * v / coeurs
    hors = total - sum(parts.values())
    return {
        "wh": total / 3600,
        "conteneurs_wh": {c: j / 3600 for c, j in sorted(parts.items())},
        "hors_conteneurs_wh": hors / 3600,
        "pas_mesures": len(utilisation) - manquants,
        "pas_manquants": manquants,
    }


def calculer(machines: dict[str, Machine], series: dict, resultats: int, pue: float = 1.0,
             intensite_g_par_kwh: float | None = None) -> dict:
    """Énergie par machine et par conteneur, E et E/R du périmètre Edge + Cloud, par modèle."""
    absentes = sorted(set(series["noeuds"]) - set(machines))
    if absentes:
        raise ValueError(f"machines non décrites : {', '.join(absentes)}")
    sans_donnees = sorted(n for n, m in machines.items() if n not in series["noeuds"])
    rapport: dict = {
        "debut": series["debut"], "fin": series["fin"], "pas_s": series["pas_s"],
        "resultats_utiles": resultats, "pue": pue, "sources": SOURCES,
        "machines_sans_donnees": sans_donnees, "modeles": {},
    }
    for modele in MODELES:
        par_machine = {n: energie_machine(machines[n], s, series["pas_s"], modele)
                       for n, s in sorted(series["noeuds"].items())}
        for e in par_machine.values():
            for cle in ("wh", "hors_conteneurs_wh"):
                e[cle] *= pue
            e["conteneurs_wh"] = {c: v * pue for c, v in e["conteneurs_wh"].items()}
        perimetre = sum(e["wh"] for n, e in par_machine.items()
                        if machines[n].role in ROLES_PERIMETRE)
        resume = {
            "machines": par_machine,
            "perimetre_wh": perimetre,
            "observation_wh": sum(e["wh"] for n, e in par_machine.items()
                                  if machines[n].role == "observation"),
            "wh_par_resultat": perimetre / resultats if resultats > 0 else None,
        }
        if intensite_g_par_kwh is not None and resultats > 0:
            # SCI sans la part fabriquée (M) : (E × I) / R.
            resume["sci_g_co2_par_resultat"] = perimetre / 1000 * intensite_g_par_kwh / resultats
        rapport["modeles"][modele] = resume
    ccf, boa = (rapport["modeles"][m]["perimetre_wh"] for m in MODELES)
    rapport["ecart_boavizta_sur_ccf"] = boa / ccf if ccf > 0 else None
    return rapport


def texte(rapport: dict) -> str:
    """Résumé lisible du rapport."""
    lignes = [f"Résultats utiles : {rapport['resultats_utiles']}  (PUE {rapport['pue']})"]
    for modele in MODELES:
        r = rapport["modeles"][modele]
        par = r["wh_par_resultat"]
        ligne = f"\n{modele} : Edge + Cloud {r['perimetre_wh']:.3f} Wh"
        lignes.append(ligne + (f" ; par résultat {par:.4f} Wh" if par is not None else ""))
        for n, e in r["machines"].items():
            lignes.append(f"  {n} : {e['wh']:.3f} Wh ({e['pas_manquants']} pas sans donnée)")
            for c, v in e["conteneurs_wh"].items():
                lignes.append(f"    {c} : {v:.3f} Wh")
            lignes.append(f"    hors conteneurs et repos : {e['hors_conteneurs_wh']:.3f} Wh")
    if rapport["ecart_boavizta_sur_ccf"] is not None:
        lignes.append(f"\nBoavizta / CCF : {rapport['ecart_boavizta_sur_ccf']:.2f}")
    if rapport["machines_sans_donnees"]:
        lignes.append(f"Machines sans données : {', '.join(rapport['machines_sans_donnees'])}")
    return "\n".join(lignes)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sous = parser.add_subparsers(dest="commande", required=True)
    c = sous.add_parser("collecter", help="séries de CPU depuis Prometheus vers un fichier JSON")
    c.add_argument("--prometheus", required=True)
    c.add_argument("--debut", required=True, help="UTC, ISO 8601")
    c.add_argument("--fin", required=True, help="UTC, ISO 8601")
    c.add_argument("--pas", type=int, default=15, help="secondes")
    c.add_argument("--fenetre", default="1m", help="fenêtre de rate()")
    c.add_argument("-o", "--sortie", type=Path, required=True)
    k = sous.add_parser("calculer", help="énergie par modèle et par résultat utile")
    k.add_argument("--machines", type=Path, required=True)
    k.add_argument("--cpu", type=Path, required=True, help="fichier produit par « collecter »")
    k.add_argument("--resultats", type=int, required=True, help="nombre de résultats utiles R")
    k.add_argument("--pue", type=float, default=1.0)
    k.add_argument("--intensite", type=float, help="gCO2e par kWh, pour (E × I) / R")
    k.add_argument("-o", "--sortie", type=Path, help="rapport JSON")
    args = parser.parse_args(argv)
    if args.commande == "collecter":
        series = collecter(args.prometheus, args.debut, args.fin, args.pas, args.fenetre)
        args.sortie.write_text(json.dumps(series, indent=1) + "\n")
        return 0
    rapport = calculer(lire_machines(args.machines), json.loads(args.cpu.read_text()),
                       args.resultats, args.pue, args.intensite)
    if args.sortie:
        args.sortie.write_text(json.dumps(rapport, indent=1, ensure_ascii=False) + "\n")
    print(texte(rapport))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Analyse des passages du banc k3s (S2-6) selon la règle écrite avant la mesure (README).

Lit les données brutes d'un dossier de passage (écrites par banc.py) et calcule, sans rien
ajuster : pour une coupure, les critères de P3 sur chaque Edge ; pour un passage au repos,
le trafic de contrôle (P4) et le coût au repos (P5). Bibliothèque standard seulement.

    python analyse.py results/            # tous les passages et le verdict
    python analyse.py results/<passage>/  # un passage
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

# Seuils de la règle (README, validés le 2026-12-04 et le 2026-12-08) : ne pas modifier.
ECART_MAX_S = 12.0  # traitement continu : aucune interruption de plus de deux segments de 6 s
TRAFIC_MAX_KBITS = 23.0  # 1 % du volume vidéo nominal (2,32 Mbit/s)
CPU_MAX_VCPU = 0.10  # 10 % d'un vCPU
MEMOIRE_MAX_OCTETS = 500 * 1024 * 1024  # 500 Mo (Mio, lecture prudente)
TAILLE_SEGMENT = 4096


def instant(ts: str) -> float:
    """Horodatage ISO 8601 UTC (« …Z ») → secondes depuis l'époque."""
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()


def lire_jsonl(chemin: Path) -> list[dict]:
    if not chemin.exists():
        return []
    lignes = []
    for ligne in chemin.read_text().splitlines():
        if ligne.strip():
            try:
                lignes.append(json.loads(ligne))
            except json.JSONDecodeError:
                continue  # dernière ligne coupée par l'arrêt du pod
    return lignes


def ecart_max(instants: list[float], debut: float, fin: float) -> float:
    """Plus longue période sans segment entre debut et fin (bornes comprises)."""
    points = sorted([debut, *[t for t in instants if debut <= t <= fin], fin])
    return max((b - a for a, b in zip(points, points[1:], strict=False)), default=fin - debut)


def numeros_manquants(numeros: list[int]) -> list[int]:
    """Numéros absents entre le plus petit et le plus grand (pertes au sens de P3)."""
    if not numeros:
        return []
    presents = set(numeros)
    return [n for n in range(min(presents), max(presents) + 1) if n not in presents]


@dataclass
class EdgeCoupure:
    """Résultat d'un Edge pour un passage de coupure."""

    noeud: str
    coupe: bool
    pods_uid: list[str]  # UID vus dans le journal du producteur pendant le passage
    redemarrages: int  # hausse de restartCount entre le début et la fin du passage
    pods_supprimes: int  # relevés où un pod du DaemonSet porte une deletionTimestamp
    ecart_max_s: float
    manquants: list[int]
    tailles_fausses: list[str]
    temoin_evince: bool  # hors décision
    temoin_eviction_s: float | None  # délai entre la coupure et la suppression du témoin
    ok: bool = field(init=False)

    def __post_init__(self) -> None:
        self.ok = (
            len(self.pods_uid) == 1
            and self.redemarrages == 0
            and self.pods_supprimes == 0
            and self.ecart_max_s <= ECART_MAX_S
            and not self.manquants
            and not self.tailles_fausses
        )


def pods_du_noeud(releve: dict, noeud: str, app: str) -> list[dict]:
    return [p for p in releve["pods"] if p.get("node") == noeud and p.get("app") == app]


def analyser_edge(dossier: Path, config: dict, noeud: str) -> EdgeCoupure:
    debut, fin = instant(config["debut"]), instant(config["fin"])
    coupure = instant(config["coupure"]) if config.get("coupure") else None
    journal = [e for e in lire_jsonl(dossier / "noeuds" / noeud / "edge" / "journal.jsonl")
               if debut <= instant(e["ts"]) <= fin]
    fichiers = json.loads((dossier / "noeuds" / noeud / "edge" / "fichiers.json").read_text())
    releves = [r for r in lire_jsonl(dossier / "pods.jsonl") if debut <= instant(r["ts"]) <= fin]

    redemarrages = 0
    if releves:
        def compte(r: dict) -> int:
            return sum(p["restarts"] for p in pods_du_noeud(r, noeud, "producteur"))
        redemarrages = max(compte(r) for r in releves) - compte(releves[0])
    supprimes = sum(1 for r in releves for p in pods_du_noeud(r, noeud, "producteur")
                    if p.get("deleted"))

    evince, delai = False, None
    uids_temoin = {p["uid"] for r in releves for p in pods_du_noeud(r, noeud, "temoin")}
    for r in releves:
        if any(p.get("deleted") for p in pods_du_noeud(r, noeud, "temoin")):
            evince = True
            if coupure is not None:
                delai = round(instant(r["ts"]) - coupure, 1)
            break
    evince = evince or len(uids_temoin) > 1

    return EdgeCoupure(
        noeud=noeud,
        coupe=noeud == config.get("noeud_coupe"),
        pods_uid=sorted({e["pod"] for e in journal}),
        redemarrages=redemarrages,
        pods_supprimes=supprimes,
        ecart_max_s=round(ecart_max([instant(e["ts"]) for e in journal], debut, fin), 3),
        manquants=numeros_manquants([int(n) for n in fichiers]),
        tailles_fausses=sorted(n for n, taille in fichiers.items() if taille != TAILLE_SEGMENT),
        temoin_evince=evince,
        temoin_eviction_s=delai,
    )


def debit_kbits(compteurs: list[dict], noeud: str, debut: float, fin: float) -> dict:
    """Débit moyen des ports de contrôle sur [debut, fin], et pic par minute (hors décision)."""
    points = [(instant(c["ts"]), c["noeuds"][noeud]) for c in compteurs
              if noeud in c["noeuds"] and debut - 1 <= instant(c["ts"]) <= fin + 1]
    if len(points) < 2:
        return {"kbits": None, "pic_minute_kbits": None}

    def controle(c: dict) -> int:
        return sum(v for k, v in c.items() if k.startswith("p"))

    (t0, c0), (t1, c1) = points[0], points[-1]
    pics = [(controle(b) - controle(a)) * 8 / (tb - ta) / 1000
            for (ta, a), (tb, b) in zip(points, points[1:], strict=False) if tb > ta]
    return {
        "kbits": round((controle(c1) - controle(c0)) * 8 / (t1 - t0) / 1000, 3),
        "pic_minute_kbits": round(max(pics), 3),
        "par_port_octets": {k: c1[k] - c0.get(k, 0) for k in c1 if k.startswith("p")},
        "tout_eth0_kbits": round((c1["tout"] - c0["tout"]) * 8 / (t1 - t0) / 1000, 3),
        "duree_s": round(t1 - t0, 1),
    }


def cout_repos(echantillons: list[dict], noeud: str, debut: float, fin: float) -> dict:
    """CPU moyen (part d'un vCPU) et mémoire maximale de l'agent : nœud moins kubepods."""
    points = [e for e in echantillons if debut <= instant(e["ts"]) <= fin and noeud in e["noeuds"]]
    if len(points) < 2:
        return {"cpu_vcpu": None, "memoire_max_octets": None}
    a, b = points[0], points[-1]
    duree = instant(b["ts"]) - instant(a["ts"])

    def cpu(e: dict) -> int:
        return e["noeuds"][noeud]["cpu_ns"] - e["noeuds"][noeud]["kubepods_cpu_ns"]

    memoires = [e["noeuds"][noeud]["mem"] - e["noeuds"][noeud]["kubepods_mem"] for e in points]
    rss = [e["noeuds"][noeud]["rss"] - e["noeuds"][noeud]["kubepods_rss"] for e in points]
    return {
        "cpu_vcpu": round((cpu(b) - cpu(a)) / 1e9 / duree, 4),
        "memoire_max_octets": max(memoires),
        "rss_max_octets": max(rss),  # hors décision : mémoire sans le cache de fichiers
        "duree_s": round(duree, 1),
    }


def analyser_passage(dossier: Path) -> dict:
    config = json.loads((dossier / "config.json").read_text())
    resultat: dict = {"passage": dossier.name, "type": config["type"],
                      "valide": config.get("valide")}
    if config["type"] == "coupure":
        edges = [analyser_edge(dossier, config, n) for n in config["agents"]]
        resultat |= {
            "duree_coupure_s": config["duree_coupure_s"],
            "noeud_coupe": config["noeud_coupe"],
            "edges": [asdict(e) for e in edges],
            "ok": all(e.ok for e in edges),
            "trafic_apres_retablissement": {
                n: debit_kbits(lire_jsonl(dossier / "compteurs.jsonl"), n,
                               instant(config["retablissement"]), instant(config["fin"]))
                for n in config["agents"]
            },
            "redemarrages_hors_edge": redemarrages_hors_edge(dossier, config),
        }
    else:
        compteurs = lire_jsonl(dossier / "compteurs.jsonl")
        cgroups = lire_jsonl(dossier / "cgroups.jsonl")
        t = {k: instant(config[k]) for k in ("debut", "fin_repos", "fin")}
        trafic = {n: debit_kbits(compteurs, n, t["debut"], t["fin"]) for n in config["agents"]}
        cout = {n: cout_repos(cgroups, n, t["debut"], t["fin_repos"]) for n in config["agents"]}
        resultat |= {
            "trafic": trafic,
            "cout": cout,
            "trafic_ok": all((v["kbits"] or 1e9) <= TRAFIC_MAX_KBITS for v in trafic.values()),
            "cout_ok": all((v["cpu_vcpu"] or 1e9) <= CPU_MAX_VCPU
                           and (v["memoire_max_octets"] or 1e18) <= MEMOIRE_MAX_OCTETS
                           for v in cout.values()),
        }
    return resultat


def redemarrages_hors_edge(dossier: Path, config: dict) -> dict[str, int]:
    """P7 : hausse de restartCount des autres pods (Cloud compris), hors décision."""
    debut, fin = instant(config["debut"]), instant(config["fin"])
    releves = [r for r in lire_jsonl(dossier / "pods.jsonl") if debut <= instant(r["ts"]) <= fin]
    if not releves:
        return {}
    premier = {p["name"]: p["restarts"] for p in releves[0]["pods"]}
    hausse: dict[str, int] = {}
    for p in releves[-1]["pods"]:
        if p.get("app") != "producteur" and p["restarts"] > premier.get(p["name"], 0):
            hausse[p["name"]] = p["restarts"] - premier.get(p["name"], 0)
    return hausse


def verdict(resultats: list[dict]) -> dict:
    """Combine les passages valides selon P2 (README) : rien n'est ajusté."""
    valides = [r for r in resultats if r.get("valide")]
    coupures = [r for r in valides if r["type"] == "coupure"]
    repos = [r for r in valides if r["type"] == "repos"]
    par_duree = {d: [r for r in coupures if r["duree_coupure_s"] == d] for d in (120, 900)}
    trafic_max = max((v["kbits"] for r in repos for v in r["trafic"].values()
                      if v["kbits"] is not None), default=None)
    cpu_max = max((v["cpu_vcpu"] for r in repos for v in r["cout"].values()
                   if v["cpu_vcpu"] is not None), default=None)
    mem_max = max((v["memoire_max_octets"] for r in repos for v in r["cout"].values()
                   if v["memoire_max_octets"] is not None), default=None)
    complet = all(len(v) >= 5 for v in par_duree.values()) and len(repos) >= 3
    criteres = {
        "coupures": all(r["ok"] for r in coupures) if coupures else None,
        "trafic": None if trafic_max is None else trafic_max <= TRAFIC_MAX_KBITS,
        "cout": None if cpu_max is None or mem_max is None
        else cpu_max <= CPU_MAX_VCPU and mem_max <= MEMOIRE_MAX_OCTETS,
    }
    return {
        "passages_valides": {"coupure_2min": len(par_duree[120]),
                             "coupure_15min": len(par_duree[900]), "repos": len(repos)},
        "complet": complet,
        "trafic_max_kbits": trafic_max,
        "cpu_max_vcpu": cpu_max,
        "memoire_max_octets": mem_max,
        "criteres": criteres,
        "k3s_retenu": complet and all(v is True for v in criteres.values()),
    }


def main(chemin: str) -> None:
    racine = Path(chemin)
    if (racine / "config.json").exists():
        print(json.dumps(analyser_passage(racine), indent=2, ensure_ascii=False))
        return
    resultats = [analyser_passage(d) for d in sorted(racine.iterdir())
                 if (d / "config.json").exists() and (d / "termine").exists()]
    sortie = {"passages": resultats, "verdict": verdict(resultats)}
    (racine / "analyse.json").write_text(json.dumps(sortie, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(sortie["verdict"], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "results")

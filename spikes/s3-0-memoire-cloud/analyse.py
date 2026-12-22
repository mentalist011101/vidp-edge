"""Analyse de la mesure S3-0 (README.md) : applique la règle de décision, sans ajustement.

Usage : python analyse.py <dossier results>
Écrit <dossier results>/resultat.json et affiche un résumé. Bibliothèque standard seulement.

Règle (validée le 2026-12-22) : option A si, sur chacun des 5 passages, la mémoire de travail
maximale du nœud reste ≤ 3,6 Gio et qu'aucun processus n'est tué ; sinon option D.
"""

from __future__ import annotations

import csv
import json
import statistics
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

GIO = 2**30
SEUIL_OCTETS = int(3.6 * GIO)
PASSAGES_ATTENDUS = 5
BLOCS_ATTENDUS = 12


@dataclass
class Passage:
    numero: int
    ws_max_gio: float | None = None  # mémoire de travail maximale, du déploiement à la fin
    ws_max_repos_gio: float | None = None
    ws_max_retranscription_gio: float | None = None
    current_max_gio: float | None = None
    anon_max_gio: float | None = None
    oom_kill: int = 0
    pods_tues: list[str] = field(default_factory=list)
    blocs_faits: int = 0
    etat_retranscription: str = ""
    calcul_s_median: float | None = None
    rss_max_retranscription_mo: int | None = None
    cpu_hote: str = ""
    tue: bool = False
    passe: bool = False
    erreurs: list[str] = field(default_factory=list)


def gio(octets: int) -> float:
    return round(octets / GIO, 3)


def lire_phases(chemin: Path) -> list[tuple[str, str]]:
    with chemin.open() as f:
        return [(ligne["ts"], ligne["phase"]) for ligne in csv.DictReader(f)]


def bornes(phases: list[tuple[str, str]]) -> dict[str, tuple[str, str]]:
    """Début et fin de chaque phase (la fin est le début de la suivante)."""
    resultat = {}
    for (debut, nom), (fin, _) in zip(phases, phases[1:], strict=False):
        resultat[nom] = (debut, fin)
    return resultat


def max_entre(echantillons: list[dict[str, str]], cle: str, debut: str, fin: str,
              inclure_fin: bool = True) -> int | None:
    """Maximum de `cle` entre deux horodatages ; une phase s'arrête juste avant la suivante."""
    # Horodatages ISO de même format : l'ordre alphabétique est l'ordre chronologique.
    valeurs = [int(e[cle]) for e in echantillons
               if debut <= e["ts"] and (e["ts"] <= fin if inclure_fin else e["ts"] < fin)]
    return max(valeurs) if valeurs else None


def pods_tues(pods: dict) -> list[str]:
    """Pods évincés ou terminés par manque de mémoire (partout), ou redémarrés (Cloud, `vidp`).

    Les redémarrages hors de `vidp` ne comptent pas : au démarrage de k3s, les pods
    d'installation de Traefik (`helm-install-*`) redémarrent souvent d'eux-mêmes.
    """
    tues = []
    for pod in pods.get("items", []):
        espace = pod["metadata"]["namespace"]
        nom = f"{espace}/{pod['metadata']['name']}"
        statut = pod.get("status", {})
        if statut.get("reason") == "Evicted":
            tues.append(f"{nom} : évincé")
            continue
        for c in statut.get("containerStatuses", []):
            raisons = {c.get("state", {}).get("terminated", {}).get("reason"),
                       c.get("lastState", {}).get("terminated", {}).get("reason")}
            if "OOMKilled" in raisons:
                tues.append(f"{nom} : OOMKilled")
            elif espace == "vidp" and c.get("restartCount", 0) > 0:
                tues.append(f"{nom} : {c['restartCount']} redémarrage(s)")
    return tues


def analyser_passage(dossier: Path, numero: int) -> Passage:
    p = Passage(numero=numero)
    try:
        info = json.loads((dossier / "passage.json").read_text())
        p.etat_retranscription = info.get("etat_retranscription", "")
        p.cpu_hote = info.get("cpu_hote", "")
        with (dossier / "echantillons.csv").open() as f:
            echantillons = list(csv.DictReader(f))
        phases = lire_phases(dossier / "phases.csv")
        pods = json.loads((dossier / "pods.json").read_text())
    except (OSError, ValueError, KeyError) as erreur:
        p.erreurs.append(f"données manquantes : {erreur}")
        p.tue = True  # sans données, le passage ne peut pas passer
        return p

    b = bornes(phases)
    fin_nom = next((nom for _, nom in phases if nom.startswith("fin_")), None)
    if "deploiement" not in b or fin_nom is None or not echantillons:
        p.erreurs.append("phases ou échantillons incomplets")
        p.tue = True
        return p
    debut, fin = b["deploiement"][0], next(ts for ts, nom in phases if nom == fin_nom)
    ws = max_entre(echantillons, "working_set", debut, fin)
    p.ws_max_gio = gio(ws) if ws is not None else None
    for phase, attribut in (("repos", "ws_max_repos_gio"),
                            ("retranscription", "ws_max_retranscription_gio")):
        if phase in b:
            valeur = max_entre(echantillons, "working_set", *b[phase], inclure_fin=False)
            setattr(p, attribut, gio(valeur) if valeur is not None else None)
    courant = max_entre(echantillons, "current", debut, fin)
    anon = max_entre(echantillons, "anon", debut, fin)
    p.current_max_gio = gio(courant) if courant is not None else None
    p.anon_max_gio = gio(anon) if anon is not None else None
    p.oom_kill = int(echantillons[-1]["oom_kill"]) - int(echantillons[0]["oom_kill"])
    p.pods_tues = pods_tues(pods)

    journal = []
    chemin_journal = dossier / "retranscription.log"
    if chemin_journal.exists():
        for ligne in chemin_journal.read_text().splitlines():
            try:
                journal.append(json.loads(ligne))
            except ValueError:
                continue
    blocs = [e for e in journal if e.get("etape") == "bloc"]
    p.blocs_faits = len(blocs)
    if blocs:
        p.calcul_s_median = statistics.median(e["calcul_s"] for e in blocs)
    rss = [e["rss_max_mo"] for e in journal if "rss_max_mo" in e]
    p.rss_max_retranscription_mo = max(rss) if rss else None

    p.tue = (p.oom_kill > 0 or bool(p.pods_tues) or p.etat_retranscription != "complete"
             or p.blocs_faits < BLOCS_ATTENDUS)
    p.passe = ws is not None and ws <= SEUIL_OCTETS and not p.tue
    return p


def verdict(passages: list[Passage]) -> str:
    if len(passages) < PASSAGES_ATTENDUS:
        return "incomplet"
    return "A" if all(p.passe for p in passages) else "D"


def main() -> None:
    racine = Path(sys.argv[1])
    dossiers = sorted(racine.glob("passage-*"), key=lambda d: int(d.name.split("-")[1]))
    passages = [analyser_passage(d, int(d.name.split("-")[1])) for d in dossiers]
    resultat = {
        "regle": "A si, sur chacun des 5 passages, mémoire de travail max ≤ 3,6 Gio et aucun "
                 "processus tué ; sinon D",
        "seuil_gio": 3.6,
        "verdict": verdict(passages),
        "passages": [asdict(p) for p in passages],
    }
    (racine / "resultat.json").write_text(json.dumps(resultat, indent=2, ensure_ascii=False) + "\n")
    print(f"verdict : {resultat['verdict']}")
    for p in passages:
        print(f"passage {p.numero} : travail max {p.ws_max_gio} Gio (repos {p.ws_max_repos_gio}, "
              f"retranscription {p.ws_max_retranscription_gio}), anon max {p.anon_max_gio} Gio, "
              f"oom_kill {p.oom_kill}, pods tués {p.pods_tues}, blocs {p.blocs_faits}, "
              f"calcul médian {p.calcul_s_median} s, passe {p.passe} {p.erreurs or ''}")


if __name__ == "__main__":
    main()

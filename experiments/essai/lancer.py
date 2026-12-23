"""Déroulé d'un essai (protocole, points 3, 4, 9 et 10) et export de son dossier.

Remise à zéro → chauffe → nominal → perturbation (retrait planifié sur l'Edge) → récupération
(jusqu'à la reprise de `edge-a`, calculée en direct, ou 15 min) → retour au nominal (caméras
arrêtées à la fin) → vidange (jusqu'à ce que plus rien n'attende, ou 30 min) → export.
"""

from __future__ import annotations

import csv
import gzip
import importlib.util
import io
import json
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from experiments.analyseur import grandeurs
from experiments.analyseur.essai import Essai as EssaiLu
from experiments.analyseur.metriques import PAS_S, REQUETES
from experiments.essai import plan as p
from experiments.essai.pilote import (
    EDGE_MESURE,
    EDGES,
    TABLES,
    Pilote,
    PiloteCompose,
    requete_copie,
)

RACINE = Path(__file__).resolve().parents[2]
VIDEOS_MD = RACINE / "experiments" / "videos.md"
TOLERANCE_PERTURBATION_S = 2.0  # point 9
OBSERVATION_RETARD_MAX_S = 60.0  # point 9
SONDAGE_S = 15.0


@dataclass
class Horloge:
    maintenant: Callable[[], float] = time.time
    dormir: Callable[[float], None] = time.sleep

    def attendre(self, t: float) -> None:
        reste = t - self.maintenant()
        if reste > 0:
            self.dormir(reste)


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def nom_dossier(essai: p.Essai, t: float) -> str:
    return (datetime.fromtimestamp(t, UTC).strftime("%Y%m%dT%H%M%SZ")
            + f"_{essai.configuration}_b{essai.bloc}")


# --- Vidéos de la caméra (point 1) ------------------------------------------------------


def lire_videos(chemin: Path = VIDEOS_MD) -> dict[str, dict]:
    """Tableau de `experiments/videos.md` : Edge → {video, fichier, sha256, duree_s}.

    Lignes de la forme `| edge-a | C1 | cam1.mp4 | <sha256> | 187.4 |` ; une empreinte qui
    n'est pas en hexadécimal (« à remplir ») est ignorée.
    """
    sortie = {}
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        cases = [c.strip().strip("`") for c in ligne.strip().strip("|").split("|")]
        if len(cases) == 5 and cases[0] in EDGES and re.fullmatch(r"[0-9a-f]{64}", cases[3]):
            sortie[cases[0]] = {"video": cases[1], "fichier": cases[2], "sha256": cases[3],
                                "duree_s": float(cases[4].replace(",", "."))}
    return sortie


REMARQUE_DEUX_EDGES = "répétition à deux Edge : chiffres non comptés (protocole, point 1)"


def videos_de_l_essai(videos: dict[str, dict], edges: tuple[str, ...]) -> dict[str, dict]:
    """Vidéos des seuls Edge de l'essai. Une empreinte manquante est refusée par la commande
    pour une mesure (k3s, point 1) ; le Compose de dev peut s'en passer."""
    return {e: v for e, v in videos.items() if e in edges}


def controle_videos(attendues: dict[str, dict], lues: dict[str, str]) -> list[str]:
    """Raisons d'invalidité : empreinte absente ou différente (point 9)."""
    raisons = []
    for edge, v in attendues.items():
        trouve = lues.get(f"{edge}:{v['fichier']}", lues.get(v["fichier"]))
        if trouve != v["sha256"]:
            raisons.append(f"vidéo de {edge} ({v['fichier']}) : empreinte {trouve or 'absente'}"
                           f" au lieu de {v['sha256'][:12]}…")
    return raisons


# --- Variables du mode (point 2) ------------------------------------------------------


def variables_manquantes(configuration: dict[str, list], variables: dict[str, str],
                         edges: tuple[str, ...] = (EDGE_MESURE,)) -> list[str]:
    """Variables du mode absentes ou différentes dans l'environnement réel de chaque Edge.

    `configuration` : service → liste « NOM=valeur » (Compose) ou {name, value} (Kubernetes).
    """
    manquantes = []
    for edge in edges:
        cles = [k for k in configuration if k == edge or k.startswith(f"{edge}/edge")]
        env: dict[str, str] = {}
        for k in cles:
            for x in configuration[k]:
                if isinstance(x, dict):
                    env[x.get("name", "")] = str(x.get("value", ""))
                else:
                    nom, _, valeur = str(x).partition("=")
                    env[nom] = valeur
        for nom, valeur in variables.items():
            if env.get(nom) != valeur:
                manquantes.append(f"{edge} : {nom}={env.get(nom)!r} au lieu de {valeur!r}")
    return manquantes


# --- Reprise calculée en direct (point 4, fin de la récupération) -----------------------


def lire_csv(texte: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(texte)))


def reprise_en_direct(pilote: Pilote, essai: p.Essai, phases: dict[str, tuple[float, float]],
                      cameras: dict[str, float]) -> float | None:
    """Temps de reprise de `edge-a` sur les données du Cloud à cet instant (règle du point 6)."""
    cloud = {t: [] for t in TABLES}
    for table in ("videos", "segments"):
        cloud[table] = lire_csv(pilote.sql_csv(requete_copie(table)))
    lu = EssaiLu(dossier=Path("."), mode=essai.mode, perturbation=essai.perturbation,
                 bloc=essai.bloc, phases=dict(phases), cameras=cameras, commandes=[],
                 cloud=cloud, buffers={}, decodage=[], metriques={})
    return grandeurs.temps_de_reprise(lu, EDGE_MESURE)


# --- Exports (point 10) -------------------------------------------------------------------


def _get_json(url: str, delai_s: float = 60) -> dict:
    with urllib.request.urlopen(url, timeout=delai_s) as r:  # noqa: S310 (URL de la config)
        return json.loads(r.read())


def exporter_prometheus(url: str, debut: float, fin: float, dossier: Path) -> list[str]:
    """`metriques/<nom>.json` pour chaque requête ; renvoie les requêtes en échec."""
    (dossier / "metriques").mkdir(exist_ok=True)
    echecs = []
    for nom, requete in REQUETES.items():
        q = urllib.parse.urlencode({"query": requete, "start": f"{debut:.3f}",
                                    "end": f"{fin:.3f}", "step": PAS_S})
        try:
            reponse = _get_json(f"{url}/api/v1/query_range?{q}")
        except OSError as e:
            echecs.append(f"{nom} : {e}")
            continue
        (dossier / "metriques" / f"{nom}.json").write_text(json.dumps(reponse))
    return echecs


def couverture_observation(dossier: Path, fin: float,
                           edges: tuple[str, ...] = (EDGE_MESURE,)) -> list[str]:
    """Point 9 : séries des Edge qui s'arrêtent plus de 60 s avant la fin de la vidange."""
    chemin = dossier / "metriques" / "attente_octets.json"
    if not chemin.exists():
        return ["données de l'observation absentes (métriques des Edge non exportées)"]
    raisons = []
    series = json.loads(chemin.read_text()).get("data", {}).get("result", [])
    vus = {s["metric"].get("node"): float(s["values"][-1][0]) for s in series if s["values"]}
    for edge in edges:
        dernier = vus.get(edge)
        if dernier is None or fin - dernier > OBSERVATION_RETARD_MAX_S:
            raisons.append(f"données de l'observation de {edge} manquantes à la fin")
    return raisons


def exporter_loki(url: str, debut: float, fin: float, dossier: Path, page: int = 5000) -> None:
    """`journaux/loki.jsonl.gz` : toutes les lignes de la durée de l'essai, par pages."""
    (dossier / "journaux").mkdir(exist_ok=True)
    depuis = int(debut * 1e9)
    with gzip.open(dossier / "journaux" / "loki.jsonl.gz", "wt", encoding="utf-8") as f:
        while True:
            q = urllib.parse.urlencode({"query": '{node=~".+"}', "start": depuis,
                                        "end": int(fin * 1e9), "limit": page,
                                        "direction": "forward"})
            flux = _get_json(f"{url}/loki/api/v1/query_range?{q}")["data"]["result"]
            lignes = sorted((int(t), s["stream"], texte) for s in flux for t, texte in s["values"])
            for t, labels, texte in lignes:
                f.write(json.dumps({"t": t, "labels": labels, "ligne": texte}) + "\n")
            if len(lignes) < page:
                break
            depuis = lignes[-1][0] + 1


def exporter_energie(url: str, debut: float, fin: float, dossier: Path) -> None:
    """`energie_cpu.json` : sortie de `energie.py collecter` (#157), chauffe → vidange."""
    chemin = RACINE / "observability" / "energie" / "energie.py"
    spec = importlib.util.spec_from_file_location("vidp_energie", chemin)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    series = module.collecter(url, iso(debut), iso(fin))
    (dossier / "energie_cpu.json").write_text(json.dumps(series, indent=1) + "\n")


def version(racine: Path = RACINE) -> dict:
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(racine), *args], capture_output=True,  # noqa: S603,S607
                              text=True, check=False).stdout.strip()
    images = racine / "deploy" / "ansible" / "images.json"
    return {"commit": git("rev-parse", "HEAD"), "modifie": bool(git("status", "--porcelain")),
            "images": json.loads(images.read_text()) if images.exists() else None}


# --- Déroulé ------------------------------------------------------------------------------


@dataclass
class Deroule:
    """État d'un essai en cours, écrit dans `phases.json`."""

    phases: dict[str, tuple[float, float]] = field(default_factory=dict)
    cameras: dict[str, float] = field(default_factory=dict)
    commandes: list[dict] = field(default_factory=list)
    invalide: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def json(self) -> dict:
        return {"schema": 1,
                "phases": {n: [iso(a), iso(b)] for n, (a, b) in self.phases.items()},
                "cameras": {e: iso(t) for e, t in self.cameras.items()},
                "commandes": self.commandes, "notes": self.notes}


def _commande(d: Deroule, pilote: Pilote, edge: str, commande: str, etat: str,
              horloge: Horloge, prevu: float | None = None, planifiee: bool = False,
              delai_s: float = 0.0) -> float:
    """Exécute, lit l'état, journalise ; renvoie l'heure de retour de la commande (la règle
    est en place au plus tard à cet instant ; un minuteur part au plus tard à cet instant)."""
    t = horloge.maintenant()
    r = (pilote.planifier_sur_edge(edge, delai_s, commande) if planifiee
         else pilote.sur_edge(edge, commande))
    t_fin = horloge.maintenant()
    lu = pilote.sur_edge(edge, etat)
    d.commandes.append({"t": iso(t), "t_fin": iso(t_fin), "machine": edge, "commande": commande,
                        "planifiee_dans_s": delai_s if planifiee else None,
                        "prevu": iso(prevu) if prevu else None, "code": r.code,
                        "erreur": r.erreur.strip()[-300:], "t_etat": iso(horloge.maintenant()),
                        "etat": lu.texte.strip()[-2000:]})
    if r.code != 0:
        d.invalide.append(f"commande en échec sur {edge} : {commande[:80]} ({r.erreur[-120:]})")
    return t_fin


def perturber(d: Deroule, pilote: Pilote, essai: p.Essai, echelle: float,
              horloge: Horloge) -> tuple[float, float]:
    """Planifie le retrait sur l'Edge, puis applique. Renvoie (application, retrait prévu)."""
    duree = p.duree_perturbation(essai, echelle)
    prevu = d.phases["nominal"][1]
    c = pilote.commandes(essai.perturbation, EDGE_MESURE, duree)
    horloge.attendre(prevu)
    planifie = None
    if c.retirer:
        planifie = _commande(d, pilote, EDGE_MESURE, c.retirer, "true", horloge, planifiee=True,
                             delai_s=duree)
    debut = _commande(d, pilote, EDGE_MESURE, c.appliquer, c.etat, horloge, prevu=prevu)
    if abs(debut - prevu) > TOLERANCE_PERTURBATION_S:
        d.invalide.append(f"perturbation appliquée à {debut - prevu:+.1f} s de l'heure prévue")
    # Retrait : à l'échéance du minuteur posé sur l'Edge (P4 : fin du `--timeout`).
    retrait = (planifie if planifie is not None else debut) + duree
    horloge.attendre(retrait)
    # État lu après le retrait (pendant une coupure, l'Edge ne répondait pas : on réessaie).
    for _ in range(int(60 / 5)):
        lu = pilote.sur_edge(EDGE_MESURE, c.etat)
        if lu.code == 0:
            break
        horloge.dormir(5)
    retire = c.retirer is None or not _encore_applique(essai.perturbation, lu.texte)
    d.commandes.append({"t": iso(horloge.maintenant()), "machine": EDGE_MESURE,
                        "commande": "(lecture après le retrait planifié)", "prevu": iso(retrait),
                        "etat": lu.texte.strip()[-2000:], "retire": retire})
    if not retire:
        d.invalide.append("perturbation non retirée à l'heure prévue")
    return debut, retrait


def _encore_applique(code: str, etat: str) -> bool:
    genre = p.PERTURBATIONS[code].genre
    if genre == "coupure":
        return "table inet" in etat and "reject" in etat
    if genre == "debit":
        return "netem" in etat
    return False


def lancer(essai: p.Essai, pilote: Pilote, runs: Path, echelle: float = 1.0,
           horloge: Horloge | None = None, videos: dict[str, dict] | None = None) -> Path:
    """Un essai complet ; renvoie son dossier (point 10)."""
    horloge = horloge or Horloge()
    videos = videos_de_l_essai(lire_videos() if videos is None else videos, pilote.edges)
    t0 = horloge.maintenant()
    dossier = runs / nom_dossier(essai, t0)
    (dossier / "configuration").mkdir(parents=True)
    plan_json = essai.plan() | {"echelle": echelle, "pilote": pilote.nom,
                                "edges": list(pilote.edges),
                                "cameras": {e: {"video": v["video"], "duree_s": v["duree_s"]}
                                            for e, v in videos.items()}}
    remarques = []
    if echelle != 1.0:
        remarques.append("durées raccourcies : vérification du script, pas une mesure")
    if len(pilote.edges) > 1:
        plan_json["repetition_deux_edges"] = True
        remarques.append(REMARQUE_DEUX_EDGES)
    if remarques:
        plan_json["remarque"] = " ; ".join(remarques)
    (dossier / "plan.json").write_text(json.dumps(plan_json, indent=1, ensure_ascii=False))
    (dossier / "version.json").write_text(json.dumps(version(), indent=1))
    d = Deroule()
    if isinstance(pilote, PiloteCompose):
        pilote.ecrire_surcharge(essai.variables, dossier / "configuration")

    pilote.remise_a_zero(essai.variables)
    ecarts = variables_manquantes(pilote.configuration(), essai.variables, pilote.edges)
    if ecarts:  # l'essai tournerait dans un autre mode : on s'arrête avant de mesurer
        (dossier / "INVALIDE").write_text("variables du mode non appliquées : "
                                          + "; ".join(ecarts) + "\n")
        raise RuntimeError(f"variables du mode non appliquées : {ecarts}")
    d.invalide += controle_videos(videos, pilote.empreintes_videos())
    d.cameras = pilote.demarrage_cameras()
    ph = essai.phases_s
    debut = horloge.maintenant()
    for nom in ("chauffe", "nominal"):
        d.phases[nom] = (debut, debut + ph[nom])
        horloge.attendre(debut + ph[nom])
        debut += ph[nom]

    application, retrait = perturber(d, pilote, essai, echelle, horloge)
    d.phases["perturbation"] = (d.phases["nominal"][1], retrait)

    # Récupération : jusqu'à la fin de la première fenêtre de 60 s qui tient le seuil.
    limite = retrait + ph["recuperation"]
    fin_recup, repris = limite, False
    while horloge.maintenant() < limite:
        tr = reprise_en_direct(pilote, essai, d.phases | {"recuperation": (retrait, limite)},
                               d.cameras)
        if tr is not None:
            fin_recup, repris = min(limite, retrait + tr + grandeurs.REPRISE_TENUE_S), True
            break
        horloge.dormir(min(SONDAGE_S, max(0.0, limite - horloge.maintenant())))
    if not repris:
        d.notes.append("non repris : récupération arrêtée à sa limite")
    horloge.attendre(fin_recup)
    d.phases["recuperation"] = (retrait, fin_recup)
    d.phases["retour"] = (fin_recup, fin_recup + ph["retour"])
    horloge.attendre(d.phases["retour"][1])
    pilote.arreter_cameras()

    # Vidange : plus rien en attente dans les buffers ni au Cloud, ou la limite.
    vidange = horloge.maintenant()
    limite = vidange + ph["vidange"]
    while True:
        attente = pilote.en_attente()
        if not any(attente.values()):
            break
        if horloge.maintenant() >= limite:
            d.notes.append(f"non vidé : {attente}")
            break
        horloge.dormir(SONDAGE_S)
    d.phases["vidange"] = (vidange, horloge.maintenant())

    exporter(dossier, pilote, d)
    (dossier / "phases.json").write_text(json.dumps(d.json(), indent=1, ensure_ascii=False))
    if d.invalide:
        (dossier / "INVALIDE").write_text("\n".join(d.invalide) + "\n")
    return dossier


def exporter(dossier: Path, pilote: Pilote, d: Deroule) -> None:
    """Données brutes du point 10 ; une erreur d'observation rend l'essai invalide (point 9)."""
    (dossier / "cloud").mkdir(exist_ok=True)
    for table in TABLES:
        (dossier / "cloud" / f"{table}.csv").write_text(pilote.sql_csv(requete_copie(table)))
    (dossier / "cloud" / "decodage.csv").write_text(pilote.verifier_segments())
    for edge in pilote.edges:
        (dossier / edge).mkdir(exist_ok=True)
        (dossier / edge / "buffer.sqlite3").write_bytes(pilote.copie_buffer(edge))
        (dossier / edge / "politique.json").write_bytes(pilote.politique(edge))
    (dossier / "configuration" / "services.json").write_text(
        json.dumps(pilote.configuration(), indent=1, ensure_ascii=False))
    (dossier / "machines.json").write_text(json.dumps(pilote.machines(), indent=1))
    _exporter_depuis_observation(dossier, pilote, d)


def _exporter_depuis_observation(dossier: Path, pilote: Pilote, d: Deroule) -> None:
    debut, fin = d.phases["chauffe"][0], d.phases["vidange"][1]
    try:
        with pilote.observation() as (prometheus, loki):
            _exporter_observation(dossier, d, prometheus, loki, debut, fin, pilote.edges)
    except RuntimeError as e:  # tunnel SSH impossible : rien n'est exporté
        d.invalide.append(f"accès à l'observation : {e}")


def _exporter_observation(dossier: Path, d: Deroule, prometheus: str, loki: str | None,
                          debut: float, fin: float,
                          edges: tuple[str, ...] = (EDGE_MESURE,)) -> None:
    echecs = exporter_prometheus(prometheus, debut, fin, dossier)
    d.invalide += [f"export Prometheus : {e}" for e in echecs]
    d.invalide += couverture_observation(dossier, fin, edges)
    d.invalide += _horloge(dossier, d)
    for nom, fonction, url in (("énergie", exporter_energie, prometheus),
                               ("journaux", exporter_loki, loki)):
        if not url:
            d.notes.append(f"{nom} : non exporté (pas d'adresse)")
            continue
        try:
            fonction(url, debut, fin, dossier)
        except (OSError, KeyError, ValueError) as e:
            d.invalide.append(f"export {nom} : {e}")


def _horloge(dossier: Path, d: Deroule) -> list[str]:
    """Point 9 : incertitude d'horloge Edge–Cloud > 0,1 s pendant la fenêtre mesurée."""
    chemin = dossier / "metriques" / "incertitude_horloge.json"
    if not chemin.exists():
        return ["incertitude d'horloge non exportée"]
    debut, fin = d.phases["nominal"][0], d.phases["retour"][1]
    raisons = []
    for s in json.loads(chemin.read_text()).get("data", {}).get("result", []):
        valeurs = [float(v) for t, v in s["values"] if debut <= float(t) < fin]
        if valeurs and max(valeurs) > 0.1:
            raisons.append(f"incertitude d'horloge {s['metric'].get('node')} = "
                           f"{max(valeurs):.3f} s > 0,1 s")
    return raisons


def campagne(essais: list[p.Essai], lancer_un: Callable[[p.Essai], Path]) -> list[Path]:
    """Essais dans l'ordre ; un essai invalide est relancé juste après son bloc (point 9)."""
    dossiers = []
    for bloc in sorted({e.bloc for e in essais}):
        a_refaire = []
        for e in (x for x in essais if x.bloc == bloc):
            dossier = lancer_un(e)
            dossiers.append(dossier)
            if (dossier / "INVALIDE").exists():
                a_refaire.append(e)
        for e in a_refaire:
            dossiers.append(lancer_un(e))
    return dossiers

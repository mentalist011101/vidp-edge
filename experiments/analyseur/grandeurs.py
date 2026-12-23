"""Grandeurs d'un essai (protocole, point 6), calculées à partir des données brutes.

Un **événement** est un segment (360p, 480p) ou un bloc de sous-titres (version `finale` ou
`brouillon`). Son **instant de capture** est `debut + debut_s + duree_s` (fin de l'élément) ;
sa **latence** est `recu` (horloge du Cloud) − instant de capture.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from experiments.analyseur.essai import FENETRE, Essai, instant

BLOC_S = 30.0  # durée nominale d'un bloc audio (contrat, section 5)
REPRISE_TENUE_S = 60.0  # le retard doit rester sous le seuil au moins 60 s (point 6)
RECUPERATION_MAX_S = 15 * 60.0  # au-delà : « non repris » (point 4)
FENETRE_VIOLATION_S = 60.0  # point 7
PART_VIOLATION = 0.01


@dataclass(frozen=True)
class Evenement:
    node: str
    video: str
    type: str  # « 360p », « 480p », « finale », « brouillon »
    numero: int  # numéro du segment ou du bloc
    capture: float
    recu: float
    debut_s: float
    duree_s: float

    @property
    def latence(self) -> float:
        return self.recu - self.capture


def _videos(essai: Essai) -> dict[str, dict]:
    return {v["id"]: v for v in essai.cloud["videos"]}


def evenements(essai: Essai) -> list[Evenement]:
    """Segments et sous-titres reçus au Cloud, avec leur instant de capture."""
    videos = _videos(essai)
    sortie = []
    for s in essai.cloud["segments"]:
        v = videos[s["video_id"]]
        debut_s, duree_s = float(s["debut_s"]), float(s["duree_s"])
        sortie.append(Evenement(v["node"], v["video"], s["variante"], int(s["numero"]),
                                instant(v["debut"]) + debut_s + duree_s, instant(s["recu"]),
                                debut_s, duree_s))
    for t in essai.cloud["sous_titres"]:
        v = videos[t["video_id"]]
        debut_s, duree_s = float(t["debut_s"]), float(t["duree_s"])
        sortie.append(Evenement(v["node"], v["video"], t["version"], int(t["bloc"]),
                                instant(v["debut"]) + debut_s + duree_s, instant(t["recu"]),
                                debut_s, duree_s))
    return sortie


def par_phase(essai: Essai, evts: list[Evenement]) -> dict[str, list[Evenement]]:
    """Événements de la fenêtre mesurée rattachés à leur phase par l'instant de capture."""
    sortie: dict[str, list[Evenement]] = defaultdict(list)
    for e in evts:
        phase = essai.phase(e.capture)
        if phase in FENETRE:
            sortie[phase].append(e)
    return sortie


# --- Pertes (point 6) -------------------------------------------------------------------------

def _recus_au_cloud(essai: Essai) -> set[tuple[str, str, str, int | None]]:
    """Clés (node, video, variante, numéro) présentes une fois au Cloud."""
    videos = _videos(essai)
    cles: set[tuple[str, str, str, int | None]] = set()
    for v in videos.values():
        cles.add((v["node"], v["video"], "video", None))
        if v.get("fin_dernier_segment"):
            cles.add((v["node"], v["video"], "fin", None))
    for s in essai.cloud["segments"]:
        v = videos[s["video_id"]]
        cles.add((v["node"], v["video"], s["variante"], int(s["numero"])))
    for r in essai.cloud["recus"]:
        v = videos[r["video_id"]]
        cles.add((v["node"], v["video"], r["variante"], int(r["numero"])))
    for t in essai.cloud["sous_titres"]:
        if t["version"] == "brouillon":  # la version envoyée par l'Edge
            v = videos[t["video_id"]]
            cles.add((v["node"], v["video"], "st", int(t["bloc"])))
    return cles


@dataclass
class Pertes:
    """Pour un Edge et une variante : inscrits au buffer, reçus, perdus (par raison), non
    livrés, et confirmés par le Cloud mais absents de ses tables (anomalie, attendu 0)."""

    inscrits: int = 0
    recus: int = 0
    perdus: dict[str, int] | None = None
    non_livres: int = 0
    confirmes_absents: int = 0

    @property
    def total(self) -> int:
        return self.inscrits - self.recus


def pertes(essai: Essai) -> dict[tuple[str, str], Pertes]:
    """Pertes par (Edge, variante) : éléments du buffer − éléments présents au Cloud."""
    recus = _recus_au_cloud(essai)
    sortie: dict[tuple[str, str], Pertes] = {}
    for node, lignes in essai.buffers.items():
        for ligne in lignes:
            variante = ligne["variante"] or ligne["type"] or "inconnu"
            if ligne["type"] in ("video", "fin"):
                variante = ligne["type"]
            p = sortie.setdefault((node, variante), Pertes(perdus={}))
            p.inscrits += 1
            numero = ligne["numero"] if variante not in ("video", "fin") else None
            present = (node, ligne["video"], variante, numero) in recus
            if present:
                p.recus += 1
            elif ligne["etat"] in ("perdu", "refuse"):
                raison = ligne["raison"] or ligne["etat"]
                p.perdus[raison] = p.perdus.get(raison, 0) + 1
            elif ligne["etat"] in ("en_attente", "differe"):
                p.non_livres += 1
            elif ligne["etat"] == "confirme":
                p.confirmes_absents += 1
    return sortie


# --- Retard et temps de reprise (point 6) -----------------------------------------------------


def retard(essai: Essai, node: str, debut: float, fin: float, pas_s: float = 1.0) -> np.ndarray:
    """Retard de l'Edge à chaque instant de [debut, fin[ (pas de 1 s) : t − (`debut` de la
    vidéo + fin du dernier segment 360p reçu sans trou avant t). NaN tant que rien n'est reçu.

    Les segments sont pris dans l'ordre des numéros à partir du plus petit : un trou bloque
    la suite jusqu'à ce qu'il soit comblé. Une seule vidéo par flux et par essai (remise à zéro
    avant chaque essai, point 4) ; s'il y en a plusieurs, la plus récente compte.
    """
    videos = [v for v in essai.cloud["videos"] if v["node"] == node]
    instants = np.arange(debut, fin, pas_s)
    sortie = np.full(instants.shape, np.nan)
    if not videos:
        return sortie
    v = max(videos, key=lambda v: instant(v["debut"]))
    t0 = instant(v["debut"])
    segs = sorted(
        (int(s["numero"]), instant(s["recu"]), float(s["debut_s"]) + float(s["duree_s"]))
         for s in essai.cloud["segments"]
         if s["video_id"] == v["id"] and s["variante"] == "360p")
    if not segs:
        return sortie
    # Instant où chaque segment devient la fin de la suite continue : le max des `recu` du
    # préfixe (il faut que tous les précédents soient arrivés).
    fins, disponibles, attendu, au_plus_tard = [], [], segs[0][0], -math.inf
    for numero, recu, fin_s in segs:
        if numero != attendu:
            break  # trou définitif à la fin de l'essai : la suite s'arrête là
        au_plus_tard = max(au_plus_tard, recu)
        disponibles.append(au_plus_tard)
        fins.append(fin_s)
        attendu += 1
    disponibles_a = np.array(disponibles)
    fins_a = np.array(fins)
    rangs = np.searchsorted(disponibles_a, instants, side="right") - 1
    connus = rangs >= 0
    sortie[connus] = instants[connus] - (t0 + fins_a[rangs[connus]])
    return sortie


def _max_glissant(serie: np.ndarray, largeur: int) -> np.ndarray:
    """Maximum de serie[i : i + largeur + 1] pour chaque i (NaN si la fenêtre en contient)."""
    n = serie.size - largeur
    if n <= 0:
        return np.array([])
    fenetres = np.lib.stride_tricks.sliding_window_view(serie, largeur + 1)
    return np.max(fenetres, axis=1)  # NaN propagé : une fenêtre incomplète ne compte pas


def temps_de_reprise(essai: Essai, node: str) -> float | None:
    """Temps de reprise (point 6, règle révisée le 2026-12-23, #188) ; None si non repris.

    Seuil : p95 des retards maximaux des fenêtres glissantes [t, t + 60 s] entièrement
    comprises dans le régime nominal (pas de 1 s : 541 fenêtres pour 10 min). Reprise :
    premier t ≥ retrait tel que le retard maximal sur [t, t + 60 s] ne dépasse pas le seuil ;
    la fenêtre doit finir dans la récupération (15 min), d'où 14 min au plus.
    """
    tenue = int(REPRISE_TENUE_S)
    n_debut, n_fin = essai.phases["nominal"]
    maxima_nominaux = _max_glissant(retard(essai, node, n_debut, n_fin + 1), tenue)
    maxima_nominaux = maxima_nominaux[~np.isnan(maxima_nominaux)]
    if maxima_nominaux.size == 0:
        return None
    seuil = float(np.percentile(maxima_nominaux, 95))
    retrait = essai.phases["perturbation"][1]
    dernier = int(RECUPERATION_MAX_S) - tenue  # la fenêtre finit au plus à retrait + 15 min
    maxima = _max_glissant(retard(essai, node, retrait, retrait + dernier + tenue + 1), tenue)
    tient = np.where(np.isnan(maxima), False, maxima <= seuil)
    indices = np.flatnonzero(tient[: dernier + 1])
    return float(indices[0]) if indices.size else None


# --- Sous-titres finals manquants (point 6) -----------------------------------------------


def finales_manquantes(essai: Essai, node: str) -> tuple[list[int], str | None]:
    """Blocs entièrement capturés avant la fin du retour au nominal sans version finale.

    Le dernier bloc, coupé par l'arrêt de la caméra, est exclu. Blocs attendus : ceux connus
    du Cloud ou du buffer, plus, s'il n'y a eu aucune reprise, tous les blocs de 30 s jusqu'à
    la fin du retour (en Cloud-only, un bloc jamais produit n'est connu nulle part). Avec des
    reprises, seuls les blocs connus comptent, et une remarque le dit.
    """
    videos = [v for v in essai.cloud["videos"] if v["node"] == node]
    if not videos:
        return [], "aucune vidéo au Cloud"
    v = max(videos, key=lambda v: instant(v["debut"]))
    t0 = instant(v["debut"])
    arret = essai.phases["retour"][1]
    connus: dict[int, float] = {}  # bloc → fin (secondes depuis le début de la vidéo)
    reprises = set()
    for t in essai.cloud["sous_titres"]:
        if t["video_id"] == v["id"]:
            connus[int(t["bloc"])] = float(t["debut_s"]) + float(t["duree_s"])
            reprises.add(int(t["reprise"]))
    for r in essai.cloud["recus"]:
        if r["video_id"] == v["id"] and r["variante"] == "opus":
            connus[int(r["numero"])] = float(r["debut_s"]) + float(r["duree_s"])
            reprises.add(int(r["reprise"]))
    for ligne in essai.buffers.get(node, []):
        if ligne["video"] == v["video"] and ligne["variante"] in ("st", "opus") and \
                ligne["debut_s"] is not None:
            connus[int(ligne["numero"])] = float(ligne["debut_s"]) + float(ligne["duree_s"])
    remarque = None
    if reprises - {0}:
        remarque = "reprises : seuls les blocs connus sont attendus"
        attendus = {b for b, f in connus.items() if t0 + f <= arret}
        coupe = max(connus) if connus else None
    else:
        complets = int((arret - t0) // BLOC_S)  # blocs 0 … complets−1 finis avant l'arrêt
        attendus = set(range(complets)) | {b for b, f in connus.items() if t0 + f <= arret}
        coupe = complets  # bloc en cours à l'arrêt de la caméra
    attendus.discard(coupe)
    finales = {int(t["bloc"]) for t in essai.cloud["sous_titres"]
               if t["video_id"] == v["id"] and t["version"] == "finale"}
    return sorted(attendus - finales), remarque


# --- Épisodes de violation (point 7) ------------------------------------------------------


def episodes_de_violation(evts: list[Evenement], slo_s: float, debut: float, fin: float,
                          pas_s: float = 1.0) -> list[tuple[float, float]]:
    """Intervalles où plus de 1 % des événements capturés dans les 60 s précédentes sont en
    retard (latence > SLO). Renvoie des (début, fin) en secondes epoch."""
    if not evts:
        return []
    captures = np.array(sorted(e.capture for e in evts))
    en_retard = np.array(sorted(e.capture for e in evts if e.latence > slo_s))
    episodes, en_cours = [], None
    for t in np.arange(debut, fin, pas_s):
        n = np.searchsorted(captures, t, "right") - np.searchsorted(
            captures, t - FENETRE_VIOLATION_S, "right")
        r = np.searchsorted(en_retard, t, "right") - np.searchsorted(
            en_retard, t - FENETRE_VIOLATION_S, "right")
        viole = n > 0 and r / n > PART_VIOLATION
        if viole and en_cours is None:
            en_cours = float(t)
        elif not viole and en_cours is not None:
            episodes.append((en_cours, float(t)))
            en_cours = None
    if en_cours is not None:
        episodes.append((en_cours, float(fin)))
    return episodes


def part_480p_remplace(essai: Essai, node: str) -> float | None:
    """Positions 480p servies en 360p (table `substitutions`) / positions 480p de la fenêtre."""
    videos = {v["id"]: v for v in essai.cloud["videos"] if v["node"] == node}
    debut, fin = essai.fenetre
    positions, remplacees = set(), set()
    for s in essai.cloud["segments"]:
        v = videos.get(s["video_id"])
        if v is not None and s["variante"] in ("360p", "480p"):
            capture = instant(v["debut"]) + float(s["debut_s"]) + float(s["duree_s"])
            if debut <= capture < fin:
                positions.add((s["video_id"], int(s["numero"])))
    for sub in essai.cloud["substitutions"]:
        if (sub["video_id"], int(sub["numero"])) in positions:
            remplacees.add((sub["video_id"], int(sub["numero"])))
    return len(remplacees) / len(positions) if positions else None


# --- Décomposition du retard (point 6, ajoutée le 2026-12-23, #207) ---------------------------

PARTS = ("edge", "attente_wan", "cloud")
TOLERANCE_COUVERTURE_S = 0.05  # bornes arrondies à la milliseconde (comme le buffer)
# Parts qui mêlent l'horloge de l'Edge (`produit`, `debut`) et celle du Cloud (`recu`) :
# l'incertitude d'horloge s'y applique (point 6).
PARTS_DEUX_HORLOGES = ("attente_wan",)


@dataclass(frozen=True)
class Decoupe:
    """Retard d'un événement découpé par étape (secondes).

    - `edge` : `produit` de l'élément envoyé (horloge de l'Edge) − instant de capture ;
    - `attente_wan` : `recu` de cet élément au Cloud − son `produit` ;
    - `cloud` : `recu` de l'événement − `recu` du dernier élément dont le Cloud a besoin.
      Absente (None) quand l'événement est lui-même l'élément envoyé (segment en EF et HY).

    L'élément envoyé est le segment lui-même (EF, HY), l'audio Opus du bloc (version finale en
    EF et HY), ou, en CO, les morceaux de l'original qui couvrent l'événement (segment 360p ou
    bloc) : leur dernier `produit` et leur dernier `recu`. Les trois parts sont alors positives
    (aux erreurs d'horloge près) et leur somme vaut la latence.
    """

    node: str
    type: str  # « 360p » ou « finale »
    numero: int
    capture: float
    edge: float
    attente_wan: float
    cloud: float | None


def _morceaux_couvrants(morceaux: list[dict], debut_s: float, fin_s: float) -> dict | None:
    """Morceaux de l'original qui recouvrent [debut_s, fin_s), résumés par leur dernier
    `produit` (l'Edge a tout produit) et leur dernier `recu` (le Cloud a tout reçu). None si
    les morceaux reçus ne couvrent pas tout l'intervalle : le Cloud n'avait pas tout."""
    if not _couvre(morceaux, debut_s, fin_s):
        return None
    couvrants = [m for m in morceaux
                 if float(m["debut_s"]) < fin_s - TOLERANCE_COUVERTURE_S
                 and float(m["debut_s"]) + float(m["duree_s"]) > debut_s + TOLERANCE_COUVERTURE_S]
    return {"produit": max((m["produit"] for m in couvrants), key=instant),
            "recu": max((m["recu"] for m in couvrants), key=instant)}


def _couvre(morceaux: list[dict], debut_s: float, fin_s: float) -> bool:
    """Les morceaux reçus couvrent-ils tout [debut_s, fin_s) ? Sinon le Cloud n'a pas pu
    produire l'événement à partir d'eux seuls : pas de découpe."""
    t = debut_s
    for m in sorted(morceaux, key=lambda m: float(m["debut_s"])):
        if float(m["debut_s"]) > t + TOLERANCE_COUVERTURE_S:
            break
        t = max(t, float(m["debut_s"]) + float(m["duree_s"]))
        if t >= fin_s - TOLERANCE_COUVERTURE_S:
            return True
    return t >= fin_s - TOLERANCE_COUVERTURE_S


def decomposition(essai: Essai, edge: str = "edge-a") -> list[Decoupe]:
    """Découpe du retard de chaque segment 360p et de chaque version finale reçus de `edge`."""
    videos = {k: v for k, v in _videos(essai).items() if v["node"] == edge}
    recus: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in essai.cloud["recus"]:
        if r["video_id"] in videos:
            recus[r["video_id"], r["variante"]].append(r)
    opus = {(vid, int(r["numero"])): r for (vid, var), lignes in recus.items() if var == "opus"
            for r in lignes}
    sortie = []

    def ajouter(type_: str, numero: int, capture: float, recu: float, envoye: dict | None,
                lui_meme: bool) -> None:
        if envoye is None:
            return
        produit, arrive = instant(envoye["produit"]), instant(envoye["recu"])
        sortie.append(Decoupe(edge, type_, numero, capture, produit - capture,
                              arrive - produit, None if lui_meme else recu - arrive))

    for s in essai.cloud["segments"]:
        v = videos.get(s["video_id"])
        if v is None or s["variante"] != "360p":
            continue
        debut, debut_s, duree_s = instant(v["debut"]), float(s["debut_s"]), float(s["duree_s"])
        capture, recu = debut + debut_s + duree_s, instant(s["recu"])
        if _cloud_only(essai, v):
            envoye = _morceaux_couvrants(recus[s["video_id"], "original"], debut_s,
                                       debut_s + duree_s)
            ajouter("360p", int(s["numero"]), capture, recu, envoye, False)
        else:
            ajouter("360p", int(s["numero"]), capture, recu, s, True)
    for t in essai.cloud["sous_titres"]:
        v = videos.get(t["video_id"])
        if v is None or t["version"] != "finale":
            continue
        debut, debut_s, duree_s = instant(v["debut"]), float(t["debut_s"]), float(t["duree_s"])
        capture, recu = debut + debut_s + duree_s, instant(t["recu"])
        if _cloud_only(essai, v):
            envoye = _morceaux_couvrants(recus[t["video_id"], "original"], debut_s,
                                       debut_s + duree_s)
        else:
            envoye = opus.get((t["video_id"], int(t["bloc"])))
        ajouter("finale", int(t["bloc"]), capture, recu, envoye, False)
    return sortie


def _cloud_only(essai: Essai, video: dict) -> bool:
    """Traitement « cloud » : colonne `traitement` de la vidéo, sinon le mode de l'essai."""
    traitement = (video.get("traitement") or "").strip()
    return traitement == "cloud" if traitement else essai.mode == "CO"


def resume_decomposition(essai: Essai, edge: str = "edge-a") -> dict:
    """Type → phase → part → {n, mediane, p95}, phases de la fenêtre mesurée rattachées par
    l'instant de capture (point 6). La part qui monte pendant la perturbation désigne l'étape
    qui limite : Edge, attente et WAN, ou Cloud."""
    sortie: dict = {}
    for d in decomposition(essai, edge):
        phase = essai.phase(d.capture)
        if phase not in FENETRE:
            continue
        for part in PARTS:
            valeur = getattr(d, part)
            if valeur is not None:
                (sortie.setdefault(d.type, {}).setdefault(phase, {})
                 .setdefault(part, [])).append(valeur)
    return {type_: {phase: {part: {"n": len(v), "mediane": float(np.median(v)),
                                   "p95": float(np.percentile(v, 95))}
                            for part, v in parts.items()}
                    for phase, parts in phases.items()}
            for type_, phases in sortie.items()}

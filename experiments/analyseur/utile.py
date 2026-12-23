"""Résultat utile (protocole, point 6) : segments, blocs de sous-titres et extraits utiles.

Entrées propres au script d'essai :
- `plan.json` → `cameras` : `{"edge-a": {"video": "C1", "duree_s": 187.4}, …}` (fichier diffusé
  en boucle et sa durée, pour situer chaque réplique dans sa boucle) ;
- `cloud/decodage.csv` : `node,video,variante,numero,decodable,duree_s` (sortie de
  `ffmpeg -v error -i <segment> -f null -` et de ffprobe sur le stockage du Cloud).

Le WER reprend la normalisation et la correction par l'écoute de S0-1 ter
(`spikes/s0-1b-whisper-corrections/summarize.py` et `rescore.py`), importées telles quelles.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import ModuleType

from experiments.analyseur.essai import Essai, instant

RACINE = Path(__file__).resolve().parents[2]
S0_1B = RACINE / "spikes" / "s0-1b-whisper-corrections"
MAX_WER = 0.20
SEGMENT_S = 6.0
TOLERANCE_S = 0.5


@cache
def _module(nom: str) -> ModuleType:
    """Charge summarize.py ou rescore.py du spike (rescore importe summarize par son nom)."""
    if str(S0_1B) not in sys.path:
        sys.path.append(str(S0_1B))
    spec = importlib.util.spec_from_file_location(f"s0_1b_{nom}", S0_1B / f"{nom}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # requis par @dataclass
    spec.loader.exec_module(module)
    return module


def normaliser(texte: str) -> str:
    return _module("summarize").normalize(texte)


@cache
def references() -> dict[str, str]:
    """Références corrigées par l'écoute à l'aveugle, comme rescore.py (en mémoire)."""
    rescore = _module("rescore")
    brutes = {p.stem: p.read_text(encoding="utf-8")
              for p in sorted((S0_1B / "references").glob("*.txt"))}
    passages = rescore.read_tsv(S0_1B / "ecoute" / "passages.tsv")
    reponses = {r["id"]: r["entendu"] for r in rescore.read_tsv(S0_1B / "ecoute" / "ecoute.tsv")}
    corrigees, _ = rescore.apply_listening(brutes, passages, reponses)
    return corrigees


def wer(reference: str, hypothese: str) -> float:
    import jiwer

    return float(jiwer.wer(normaliser(reference), normaliser(hypothese)))


# --- WER par boucle -----------------------------------------------------------------------


@dataclass(frozen=True)
class Boucle:
    node: str
    indice: int  # 0 : première boucle depuis le démarrage de la caméra
    debut: float  # secondes epoch
    fin: float
    wer: float
    mots: int  # répliques rattachées


def _derniere_video(essai: Essai, node: str) -> dict | None:
    videos = [v for v in essai.cloud["videos"] if v["node"] == node]
    return max(videos, key=lambda v: instant(v["debut"])) if videos else None


def boucles(essai: Essai, node: str, refs: dict[str, str] | None = None) -> list[Boucle]:
    """WER de chaque boucle complète de la vidéo dans la fenêtre mesurée.

    Chaque réplique finale est rattachée à la boucle qui contient son milieu
    (`debut` + temps de la réplique − démarrage de la caméra, divisé par la durée du fichier).
    """
    camera = essai.plan.get("cameras", {}).get(node)
    v = _derniere_video(essai, node)
    if not camera or v is None or node not in essai.cameras:
        return []
    refs = refs if refs is not None else references()
    reference = refs[camera["video"]]
    duree, depart, t0 = float(camera["duree_s"]), essai.cameras[node], instant(v["debut"])
    debut, fin = essai.fenetre
    premiere = int(-(-(debut - depart) // duree))  # première boucle qui commence dans la fenêtre
    textes: dict[int, list[tuple[float, str]]] = defaultdict(list)
    for t in essai.cloud["sous_titres"]:
        if t["video_id"] != v["id"] or t["version"] != "finale":
            continue
        for r in json.loads(t["repliques"] or "[]"):
            milieu = t0 + (float(r["debut_s"]) + float(r["fin_s"])) / 2
            textes[int((milieu - depart) // duree)].append((milieu, r["texte"]))
    sortie = []
    k = premiere
    while depart + (k + 1) * duree <= fin:
        hyp = " ".join(texte for _, texte in sorted(textes.get(k, [])))
        sortie.append(Boucle(node, k, depart + k * duree, depart + (k + 1) * duree,
                             wer(reference, hyp), len(textes.get(k, []))))
        k += 1
    return sortie


# --- Segments, blocs et extraits utiles ---------------------------------------------------


def _decodage(essai: Essai) -> dict[tuple[str, str, str, int], tuple[bool, float]]:
    return {(d["node"], d["video"], d["variante"], int(d["numero"])):
            (d["decodable"].strip().lower() in ("1", "true", "t", "oui"), float(d["duree_s"]))
            for d in essai.decodage}


def segments_utiles(essai: Essai, node: str) -> dict[tuple[str, int], bool]:
    """(variante, numéro) → utile, pour chaque segment 360p ou 480p reçu au Cloud.

    Utile : présent une fois, même SHA-256 qu'à l'Edge (sauf en CO, où il est produit au
    Cloud), décodable, durée 6 s ± 0,5 s sauf le dernier de sa variante.
    """
    v = _derniere_video(essai, node)
    if v is None:
        return {}
    lignes = [s for s in essai.cloud["segments"] if s["video_id"] == v["id"]]
    vus = Counter((s["variante"], int(s["numero"])) for s in lignes)
    edge = {(e["variante"], e["numero"]): e["sha256"] for e in essai.buffers.get(node, [])
            if e["variante"] in ("360p", "480p")}
    decodage = _decodage(essai)
    derniers = {var: max(n for (w, n) in vus if w == var) for var, _ in vus}
    sortie = {}
    for s in lignes:
        cle = (s["variante"], int(s["numero"]))
        decodable, duree = decodage.get((node, v["video"], *cle), (False, 0.0))
        empreinte = essai.mode == "CO" or edge.get(cle) == s["sha256"]
        bonne_duree = cle[1] == derniers[cle[0]] or abs(duree - SEGMENT_S) <= TOLERANCE_S
        sortie[cle] = vus[cle] == 1 and empreinte and decodable and bonne_duree
    return sortie


def blocs_utiles(essai: Essai, node: str, boucles_: list[Boucle]) -> dict[int, bool | None]:
    """Bloc → utile (finale présente une fois et WER de sa boucle ≤ 20 %) ; None si le milieu
    du bloc tombe hors d'une boucle complète de la fenêtre (WER non évaluable). Un bloc sans
    parole est utile s'il a sa version finale."""
    v = _derniere_video(essai, node)
    camera = essai.plan.get("cameras", {}).get(node)
    if v is None or not camera:
        return {}
    t0 = instant(v["debut"])
    wer_de = {b.indice: b.wer for b in boucles_}
    duree, depart = float(camera["duree_s"]), essai.cameras[node]
    finales = [t for t in essai.cloud["sous_titres"]
               if t["video_id"] == v["id"] and t["version"] == "finale"]
    nombre = Counter(int(t["bloc"]) for t in finales)
    sortie: dict[int, bool | None] = {}
    for t in finales:
        bloc = int(t["bloc"])
        if nombre[bloc] != 1:
            sortie[bloc] = False
            continue
        if t["voix"].strip().lower() in ("f", "false", "0"):
            sortie[bloc] = True
            continue
        milieu = t0 + float(t["debut_s"]) + float(t["duree_s"]) / 2
        k = int((milieu - depart) // duree)
        sortie[bloc] = None if k not in wer_de else wer_de[k] <= MAX_WER
    return sortie


@dataclass
class Extraits:
    positions: int  # positions de 6 s de la fenêtre mesurée (segment 360p attendu)
    utiles: int
    non_evaluables: int  # bloc qui la couvre hors d'une boucle complète


def extraits_utiles(essai: Essai, node: str, boucles_: list[Boucle]) -> Extraits:
    """Positions de 6 s de la fenêtre dont le 360p, le 480p et le bloc qui les couvre sont
    utiles (unité R de l'énergie). Positions attendues : de la fenêtre mesurée, à pas de 6 s
    depuis le début de la vidéo, segment entièrement capturé dans la fenêtre."""
    v = _derniere_video(essai, node)
    if v is None:
        return Extraits(0, 0, 0)
    t0 = instant(v["debut"])
    debut, fin = essai.fenetre
    segs = segments_utiles(essai, node)
    blocs = blocs_utiles(essai, node, boucles_)
    bornes = {}  # bloc → (début_s, fin_s)
    for t in essai.cloud["sous_titres"]:
        if t["video_id"] == v["id"] and t["version"] == "finale":
            bornes[int(t["bloc"])] = (float(t["debut_s"]),
                                     float(t["debut_s"]) + float(t["duree_s"]))
    positions = utiles = non_evaluables = 0
    n = max(0, int(-(-(debut - t0 - SEGMENT_S) // SEGMENT_S)))
    while t0 + (n + 1) * SEGMENT_S < fin:  # capture dans [début, fin[, comme les phases
        positions += 1
        milieu = (n + 0.5) * SEGMENT_S
        bloc = next((b for b, (d, f) in bornes.items() if d <= milieu < f), None)
        etat_bloc = blocs.get(bloc) if bloc is not None else False
        video_ok = segs.get(("360p", n), False) and segs.get(("480p", n), False)
        if etat_bloc is None and video_ok:
            non_evaluables += 1
        elif etat_bloc and video_ok:
            utiles += 1
        n += 1
    return Extraits(positions, utiles, non_evaluables)


def ecrire_decodage(chemin: Path, lignes: list[dict]) -> None:
    """Écrit cloud/decodage.csv (utilisé par le script d'essai et les tests)."""
    with chemin.open("w", newline="") as f:
        w = csv.DictWriter(f, ["node", "video", "variante", "numero", "decodable", "duree_s"])
        w.writeheader()
        w.writerows(lignes)

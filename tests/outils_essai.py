"""Fabrique de dossiers d'essai synthétiques (protocole, point 10) pour tester l'analyse.

Chaque Edge a une vidéo qui commence à T0 ; un segment par 6 s et par variante, un bloc par
30 s. La latence de chaque élément est donnée par une fonction de son instant de capture, ce
qui permet de simuler une perturbation (latence qui monte puis redescend).
"""

from __future__ import annotations

import csv
import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from edge.buffer import _SCHEMA

T0 = datetime(2027, 1, 12, 9, 0, tzinfo=UTC).timestamp()
SEG_S = 6.0
BLOC_S = 30.0
BOUCLE_S = 180.0  # durée du fichier diffusé en boucle par la caméra
# Durées réduites pour les tests (le protocole : 5, 10, 2 ou 10, 15 au plus, 5, 30 min).
PHASES = {"chauffe": 60.0, "nominal": 600.0, "perturbation": 120.0, "recuperation": 300.0,
          "retour": 300.0, "vidange": 120.0}
COLONNES = {
    "videos": ["id", "node", "video", "titre", "mode", "debut", "segment_s", "bloc_audio_s",
               "variantes", "audio", "empreinte", "recu", "fin_dernier_segment", "fin_produit",
               "fin_recu", "traitement"],
    "segments": ["video_id", "variante", "numero", "reprise", "debut_s", "duree_s", "octets",
                 "sha256", "produit", "recu"],
    "sous_titres": ["video_id", "bloc", "version", "reprise", "debut_s", "duree_s", "modele",
                    "voix", "langue", "proba_langue", "incertain", "calcul_s", "repliques",
                    "empreinte", "produit", "recu"],
    "recus": ["video_id", "variante", "numero", "reprise", "debut_s", "duree_s", "octets",
              "sha256", "produit", "recu"],
    "travaux": ["id", "type", "cle", "video_id", "etat", "cree", "pris", "fini"],
    "substitutions": ["video_id", "numero", "publie"],
}


def pg(t: float) -> str:
    """Horodatage au format de sortie de PostgreSQL (« +00 »)."""
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + "+00"


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def bornes() -> dict[str, tuple[float, float]]:
    """Phases successives à partir de T0 (la chauffe commence avec la vidéo)."""
    t, sortie = T0, {}
    for nom, duree in PHASES.items():
        sortie[nom] = (t, t + duree)
        t += duree
    return sortie


Latence = Callable[[float], float | None]  # capture → latence (s), None : jamais reçu


def fabriquer(dossier: Path, mode: str = "HY", perturbation: str = "P1", bloc: int = 1,
              latence: dict[str, Latence] | None = None,
              latence_st: Latence | None = None,
              manquent_buffer: frozenset[tuple[str, int]] = frozenset(),
              invalide: str | None = None,
              repliques: Callable[[str, int], list[dict]] | None = None) -> Path:
    """Écrit un dossier d'essai. `latence` : Edge → fonction de latence des segments ;
    `repliques` : (Edge, bloc) → répliques de la version finale (positions dans la vidéo)."""
    latence = latence or {}
    ph = bornes()
    arret = ph["retour"][1]
    dossier.mkdir(parents=True)
    (dossier / "plan.json").write_text(json.dumps(
        {"mode": mode, "perturbation": perturbation, "bloc": bloc, "rang": 1,
         "cameras": {"edge-a": {"video": "C1", "duree_s": BOUCLE_S},
                     "edge-b": {"video": "C6", "duree_s": BOUCLE_S}}}))
    (dossier / "phases.json").write_text(json.dumps({
        "schema": 1, "phases": {n: [iso(a), iso(b)] for n, (a, b) in ph.items()},
        "cameras": {"edge-a": iso(T0), "edge-b": iso(T0)}, "commandes": []}))
    tables: dict[str, list[dict]] = {t: [] for t in COLONNES}
    decodage = []
    for vid, node in enumerate(("edge-a", "edge-b"), start=1):
        lat = latence.get(node, lambda c: 1.0)
        video = f"cam-{node}"
        tables["videos"].append({
            "id": vid, "node": node, "video": video, "titre": "x", "mode": "direct",
            "debut": pg(T0), "segment_s": 6, "bloc_audio_s": 30, "variantes": "{360p,480p}",
            "audio": "t", "empreinte": "e", "recu": pg(T0 + 1), "fin_dernier_segment": "",
            "fin_produit": "", "fin_recu": "", "traitement": "edge"})
        buffer = []
        n = 0
        while T0 + (n + 1) * SEG_S <= arret:
            capture = T0 + (n + 1) * SEG_S
            for variante in ("360p", "480p"):
                d = lat(capture)
                buffer.append(_element(video, variante, n, n * SEG_S, SEG_S,
                                       "en_attente" if d is None else "confirme"))
                if d is not None:
                    tables["segments"].append({
                        "video_id": vid, "variante": variante, "numero": n, "reprise": 0,
                        "debut_s": n * SEG_S, "duree_s": SEG_S, "octets": 1000,
                        "sha256": "s", "produit": pg(capture), "recu": pg(capture + d)})
                    decodage.append({"node": node, "video": video, "variante": variante,
                                     "numero": n, "decodable": "true", "duree_s": SEG_S})
            n += 1
        b = 0
        while T0 + (b + 1) * BLOC_S <= arret + BLOC_S:  # le bloc coupé à l'arrêt est publié
            fin = min(T0 + (b + 1) * BLOC_S, arret)
            debut_s, duree_s = b * BLOC_S, fin - T0 - b * BLOC_S
            if (node, b) not in manquent_buffer:
                buffer.append(_element(video, "st", b, debut_s, duree_s, "confirme"))
                for version, ecart in (("brouillon", 5.0), ("finale", None)):
                    d = ecart if version == "brouillon" else (
                        latence_st(fin) if latence_st else 60.0)
                    if d is None:
                        continue
                    textes = repliques(node, b) if repliques and version == "finale" else []
                    tables["sous_titres"].append({
                        "video_id": vid, "bloc": b, "version": version, "reprise": 0,
                        "debut_s": debut_s, "duree_s": duree_s, "modele": "m", "voix": "t",
                        "langue": "fr", "proba_langue": 0.9, "incertain": "f", "calcul_s": 1,
                        "repliques": json.dumps(textes), "empreinte": "e", "produit": pg(fin),
                        "recu": pg(fin + d)})
            b += 1
        buffer.append({**_element(video, None, None, None, None, "confirme"), "type": "video",
                       "cle": f"{node}/{video}/-/-"})
        _sqlite(dossier / node / "buffer.sqlite3", buffer, node)
    (dossier / "cloud").mkdir()
    for table, lignes in tables.items():
        with (dossier / "cloud" / f"{table}.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, COLONNES[table])
            w.writeheader()
            w.writerows(lignes)
    with (dossier / "cloud" / "decodage.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, ["node", "video", "variante", "numero", "decodable", "duree_s"])
        w.writeheader()
        w.writerows(decodage)
    if invalide:
        (dossier / "INVALIDE").write_text(invalide)
    return dossier


def _element(video: str, variante: str | None, numero: int | None, debut_s: float | None,
             duree_s: float | None, etat: str) -> dict:
    return {"type": "st" if variante == "st" else "segment", "video": video,
            "numero": numero, "variante": variante, "etat": etat,
            "sha256": "s" if variante else None, "raison": None, "debut_s": debut_s,
            "duree_s": duree_s, "cle": f"{video}/{numero}/{variante}"}


def _sqlite(chemin: Path, lignes: list[dict], node: str) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(chemin)
    conn.executescript(_SCHEMA)
    for i, x in enumerate(lignes):
        conn.execute(
            "INSERT INTO elements (cle, descripteur, type, video, numero, variante, sha256,"
            " priorite, ordre, etat, raison, inscrit, debut_s, duree_s)"
            " VALUES (?,?,?,?,?,?,?,0,0,?,?,?,?,?)",
            (f"{node}/{x['cle']}", f"d{i}.json", x["type"], x["video"], x["numero"],
             x["variante"], x.get("sha256"), x["etat"], x["raison"], iso(T0), x["debut_s"],
             x["duree_s"]))
    conn.commit()
    conn.close()


def matrice(series: list[tuple[dict, Callable[[float], float]]], pas_s: float = 15.0) -> dict:
    """Réponse `query_range` de Prometheus sur toute la durée de l'essai."""
    ph = bornes()
    debut, fin = ph["chauffe"][0], ph["vidange"][1]
    t = [debut + i * pas_s for i in range(int((fin - debut) // pas_s) + 1)]
    return {"status": "success", "data": {"resultType": "matrix", "result": [
        {"metric": labels, "values": [[x, str(f(x))] for x in t]} for labels, f in series]}}


def ecrire_metriques(dossier: Path, exports: dict[str, dict]) -> None:
    (dossier / "metriques").mkdir(exist_ok=True)
    for nom, contenu in exports.items():
        (dossier / "metriques" / f"{nom}.json").write_text(json.dumps(contenu))

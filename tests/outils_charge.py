"""Faux buffer d'Edge en mode EF pour les tests du test de charge (T5) : descripteurs et
fichiers au format du contrat (INTERFACES, section 5), sans vraie vidéo."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

NODE, VIDEO = "edge-a", "cam1-20261224-090000"


def _deposer(buffer: Path, file: str, d: dict, contenu: bytes) -> None:
    (buffer / d["fichier"]).parent.mkdir(parents=True, exist_ok=True)
    (buffer / d["fichier"]).write_bytes(contenu)
    d |= {"octets": len(contenu), "sha256": hashlib.sha256(contenu).hexdigest()}
    (buffer / file).mkdir(exist_ok=True)
    (buffer / file / (d["cle"].replace("/", "__") + ".json")).write_text(json.dumps(d))


def faux_buffer(buffer: Path, blocs: int = 3, sans: set[tuple] | None = None,
                traitement: str = "edge") -> Path:
    """Vidéo de `blocs` blocs : segments 360p/480p, blocs Opus et brouillons ; `sans` retire
    des éléments (type, variante, numéro). Une moitié dans envoye/, le reste dans a-envoyer/."""
    sans = sans or set()
    meta = {"schema": 1, "node": NODE, "video": VIDEO, "titre": "Caméra 1", "mode": "direct",
            "debut": "2026-12-24T09:00:00.000Z", "segment_s": 6, "bloc_audio_s": 30,
            "variantes": ["360p", "480p"], "audio": True, "traitement": traitement}
    base = {"schema": 1, "node": NODE, "video": VIDEO, "reprise": 0,
            "produit": "2026-12-24T09:00:10.000Z"}
    _deposer(buffer, "envoye", base | {"type": "video", "cle": f"{NODE}/{VIDEO}",
                                       "fichier": f"videos/{VIDEO}/video.json"},
             json.dumps(meta).encode())
    rang = 0
    for k in range(blocs):
        for n in range(5 * k, 5 * k + 5):
            for v in ("360p", "480p"):
                if ("segment", v, n) in sans:
                    continue
                rang += 1
                _deposer(buffer, "envoye" if rang % 2 else "a-envoyer", base | {
                    "type": "segment", "cle": f"{NODE}/{VIDEO}/{n}/{v}", "numero": n,
                    "variante": v, "fichier": f"videos/{VIDEO}/{v}/seg_{n:06d}.ts",
                    "debut_s": 6.0 * n, "duree_s": 6.0}, f"ts {v} {n}".encode() * 50)
        if ("audio", "opus", k) not in sans:
            _deposer(buffer, "envoye", base | {
                "type": "audio", "cle": f"{NODE}/{VIDEO}/{k}/opus", "numero": k,
                "variante": "opus", "fichier": f"videos/{VIDEO}/audio/blk_{k:06d}.opus",
                "debut_s": 30.0 * k, "duree_s": 30.0}, f"opus {k}".encode() * 40)
        if ("st", "st", k) not in sans:
            st = {"schema": 1, "node": NODE, "video": VIDEO, "bloc": k, "reprise": 0,
                  "debut_s": 30.0 * k, "duree_s": 30.0, "version": "brouillon",
                  "modele": "small", "voix": True, "langue": "fr", "proba_langue": 0.9,
                  "incertain": False,
                  "segments": [{"debut_s": 30.0 * k + 1.5, "fin_s": 30.0 * k + 4.0,
                                "texte": f"phrase {k}", "logprob": -0.3}],
                  "produit": "2026-12-24T09:00:40.000Z", "calcul_s": 9.0}
            _deposer(buffer, "envoye", base | {
                "type": "st", "cle": f"{NODE}/{VIDEO}/{k}/st", "numero": k, "variante": "st",
                "fichier": f"videos/{VIDEO}/st/blk_{k:06d}.json"},
                json.dumps(st).encode())
    return buffer

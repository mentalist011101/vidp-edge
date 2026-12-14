"""Écritures atomiques et empreintes de fichiers (D4 : jamais de fichier à moitié écrit)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from pydantic import BaseModel


def ecrire_atomique(chemin: Path, contenu: bytes) -> None:
    """Écrit dans `chemin.tmp`, force l'écriture sur disque, puis renomme en `chemin`."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(chemin.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(contenu)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, chemin)


def ecrire_json(chemin: Path, donnees: BaseModel | dict) -> None:
    """Écrit un modèle pydantic ou un dictionnaire en JSON, de façon atomique."""
    if isinstance(donnees, BaseModel):
        texte = donnees.model_dump_json(indent=2, by_alias=True)
    else:
        texte = json.dumps(donnees, ensure_ascii=False, indent=2)
    ecrire_atomique(chemin, (texte + "\n").encode())


def sha256(chemin: Path) -> str:
    """Empreinte SHA-256 du fichier, en hexadécimal."""
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return h.hexdigest()

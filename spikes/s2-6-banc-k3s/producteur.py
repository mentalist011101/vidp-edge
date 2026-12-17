"""Charge témoin du banc k3s (amendement B) : un segment factice toutes les 6 s.

Tourne dans un pod (image python:3.12-alpine, bibliothèque standard seulement). Écrit dans
DOSSIER un fichier seg_NNNNNN.bin de TAILLE octets toutes les PERIODE secondes (écriture .tmp
puis renommage, D4) et ajoute une ligne JSON par segment à DOSSIER/journal.jsonl :
{"n": 17, "ts": "2026-12-15T17:00:00.123Z", "pod": "<uid>", "role": "edge"}.

Au démarrage, reprend la numérotation au plus grand numéro présent dans DOSSIER : un pod
recréé ne repart pas de zéro, et un trou dans les numéros signale une perte.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path

DOSSIER = Path(os.environ.get("DOSSIER", "/data"))
PERIODE = float(os.environ.get("PERIODE_S", "6"))
TAILLE = int(os.environ.get("TAILLE", "4096"))
POD = os.environ.get("POD_UID", "?")
ROLE = os.environ.get("ROLE", "edge")
MOTIF = re.compile(r"^seg_(\d{6})\.bin$")


def maintenant() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def prochain_numero(dossier: Path) -> int:
    numeros = [int(m.group(1)) for f in dossier.iterdir() if (m := MOTIF.match(f.name))]
    return max(numeros, default=-1) + 1


def ecrire_segment(dossier: Path, n: int) -> None:
    final = dossier / f"seg_{n:06d}.bin"
    tmp = final.with_suffix(".tmp")
    entete = f"{n:06d}".encode()
    with open(tmp, "wb") as f:
        f.write(entete + b"\0" * (TAILLE - len(entete)))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, final)


def main() -> None:
    DOSSIER.mkdir(parents=True, exist_ok=True)
    n = prochain_numero(DOSSIER)
    prochain = time.monotonic()
    with open(DOSSIER / "journal.jsonl", "a", buffering=1) as journal:
        while True:
            ecrire_segment(DOSSIER, n)
            journal.write(json.dumps({"n": n, "ts": maintenant(), "pod": POD, "role": ROLE}) + "\n")
            n += 1
            prochain += PERIODE
            time.sleep(max(0.0, prochain - time.monotonic()))


if __name__ == "__main__":
    main()

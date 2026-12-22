"""Échantillonneur de la mesure S3-0 (README.md) : lit le cgroup v2 du nœud k3d chaque seconde.

Usage : python echantillonner.py <identifiant complet du conteneur> <fichier CSV> <fichier d'arrêt>
S'arrête quand le fichier d'arrêt existe. Colonnes : horodatage UTC à la milliseconde, puis
octets de memory.current, anon, file, inactive_file, mémoire de travail (current − inactive_file),
memory.peak (vide si absent) et compteur oom_kill de memory.events.
"""

from __future__ import annotations

import csv
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

CANDIDATS = ("/sys/fs/cgroup/system.slice/docker-{id}.scope", "/sys/fs/cgroup/docker/{id}")


def dossier_cgroup(conteneur: str) -> Path:
    for modele in CANDIDATS:
        dossier = Path(modele.format(id=conteneur))
        if (dossier / "memory.current").exists():
            return dossier
    raise SystemExit(f"cgroup v2 du conteneur {conteneur} introuvable")


def cles(fichier: Path) -> dict[str, int]:
    return {k: int(v) for k, v in (ligne.split() for ligne in fichier.read_text().splitlines())}


def lire(dossier: Path) -> dict[str, int | str]:
    courant = int((dossier / "memory.current").read_text())
    stat = cles(dossier / "memory.stat")
    pic = dossier / "memory.peak"
    return {
        "ts": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "current": courant,
        "anon": stat["anon"],
        "file": stat["file"],
        "inactive_file": stat["inactive_file"],
        "working_set": courant - stat["inactive_file"],
        "peak": int(pic.read_text()) if pic.exists() else "",
        "oom_kill": cles(dossier / "memory.events").get("oom_kill", 0),
    }


def main() -> None:
    conteneur, sortie, arret = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    dossier = dossier_cgroup(conteneur)
    colonnes = ["ts", "current", "anon", "file", "inactive_file", "working_set", "peak",
                "oom_kill"]
    with sortie.open("w", newline="") as f:
        ecrivain = csv.DictWriter(f, fieldnames=colonnes)
        ecrivain.writeheader()
        while not arret.exists():
            debut = time.monotonic()
            try:
                ecrivain.writerow(lire(dossier))
            except FileNotFoundError:  # nœud supprimé : fin de la mesure
                break
            f.flush()
            time.sleep(max(0.0, 1.0 - (time.monotonic() - debut)))


if __name__ == "__main__":
    main()

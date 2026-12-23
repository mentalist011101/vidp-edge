"""Vérification du décodage des segments sur le stockage du Cloud (protocole, point 6).

Exécuté **dans le conteneur cloud-worker** (ffmpeg et le volume des médias), lu sur l'entrée
standard par `python -`. Écrit `node,video,variante,numero,decodable,duree_s` en CSV.
Bibliothèque standard seulement.
"""
# ruff: noqa: S603, S607  (ffmpeg et ffprobe du conteneur, chemins du stockage du Cloud)

import csv
import os
import re
import subprocess
import sys
from pathlib import Path

racine = Path(os.environ.get("CLOUD_MEDIA_DIR", "/data/media"))
sortie = csv.writer(sys.stdout)
sortie.writerow(["node", "video", "variante", "numero", "decodable", "duree_s"])
for chemin in sorted(racine.glob("*/*/*/seg_*.ts")):
    node, video, variante = chemin.parts[-4:-1]
    if variante not in ("360p", "480p"):
        continue
    numero = int(re.sub(r"\D", "", chemin.stem))
    erreurs = subprocess.run(["ffmpeg", "-v", "error", "-i", str(chemin), "-f", "null", "-"],
                             capture_output=True, text=True, check=False)
    duree = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "csv=p=0", str(chemin)], capture_output=True, text=True,
                           check=False).stdout.strip()
    decodable = erreurs.returncode == 0 and not erreurs.stderr.strip()
    sortie.writerow([node, video, variante, numero, str(decodable).lower(), duree or "0"])

"""S6-4 — Campagne : 5 passages alternés de 7 configurations sur C1 et C6, puis l'analyse.

    uv run python spikes/s6-4-modeles-vad/campagne.py camera/videos/cam1.mp4 camera/videos/cam2.mp4

Étapes (README, « Méthode ») : empreintes des vidéos contrôlées contre `experiments/videos.md` ;
machine relevée ; blocs de 30 s en 16 kHz mono (comme l'Edge) ; pour chaque passage, ordre des
configurations tiré (graine fixe) ; un processus par configuration et par vidéo. Les données
brutes vont dans `results/<horodatage>/`, jamais réécrites.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import random
import subprocess
import sys
from pathlib import Path

ICI = Path(__file__).resolve().parent
RACINE = ICI.parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(ICI))

from transcrire import CONFIGURATIONS  # noqa: E402

from experiments.essai.lancer import lire_videos  # noqa: E402

PASSAGES = 5
GRAINE = 20261223
VIDEOS = {"cam1.mp4": "C1", "cam2.mp4": "C6"}  # protocole S6, point 1


def ordre(passage: int, graine: int = GRAINE) -> list[str]:
    """Ordre des configurations dans un passage : tiré, différent d'un passage à l'autre."""
    noms = sorted(CONFIGURATIONS)
    random.Random(graine + passage).shuffle(noms)  # noqa: S311 (ordre des essais)
    return noms


def sha256(chemin: Path) -> str:
    h = hashlib.sha256()
    with chemin.open("rb") as f:
        for morceau in iter(lambda: f.read(1 << 20), b""):
            h.update(morceau)
    return h.hexdigest()


def controler(videos: list[Path]) -> dict[str, str]:
    """Vidéo → nom (C1, C6), après contrôle de l'empreinte de `experiments/videos.md`."""
    attendues = {v["fichier"]: v for v in lire_videos().values()}
    noms = {}
    for v in videos:
        if v.name not in VIDEOS or v.name not in attendues:
            raise SystemExit(f"{v} : attendu cam1.mp4 ou cam2.mp4 (experiments/videos.md)")
        trouve = sha256(v)
        if trouve != attendues[v.name]["sha256"]:
            raise SystemExit(f"{v} : empreinte {trouve[:12]}… au lieu de "
                             f"{attendues[v.name]['sha256'][:12]}… (videos.md)")
        noms[str(v)] = VIDEOS[v.name]
    return noms


def decouper(video: Path, dossier: Path) -> None:
    """Blocs de 30 s, 16 kHz mono 16 bits (comme la sortie audio de l'Edge, S1-a)."""
    dossier.mkdir(parents=True, exist_ok=True)
    commande = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
                "-f", "segment", "-segment_time", "30", str(dossier / "bloc_%03d.wav")]
    subprocess.run(commande, check=True)  # noqa: S603 (ffmpeg du PATH, vidéo contrôlée)


def machine() -> dict:
    def sortie(*cmd: str) -> str:
        return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout  # noqa: S603

    git = ("git", "-C", str(RACINE))
    return {"lscpu": sortie("lscpu"), "nproc": sortie("nproc").strip(),
            "memoire": sortie("free", "-m"), "noyau": sortie("uname", "-r").strip(),
            "commit": sortie(*git, "rev-parse", "HEAD").strip(),
            "modifie": bool(sortie(*git, "status", "--porcelain", "--", "spikes/s6-4-modeles-vad"))}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("videos", type=Path, nargs="+", help="cam1.mp4 et cam2.mp4 préparés")
    p.add_argument("--passages", type=int, default=PASSAGES)
    p.add_argument("--resultats", type=Path, default=ICI / "results")
    args = p.parse_args()

    noms = controler(args.videos)
    horodatage = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    dossier = args.resultats / horodatage
    dossier.mkdir(parents=True)
    plan = {"passages": args.passages, "graine": GRAINE, "videos": noms,
            "ordres": {p: ordre(p) for p in range(1, args.passages + 1)},
            "configurations": {n: list(c) for n, c in CONFIGURATIONS.items()},
            "machine": machine(), "debut_utc": horodatage}
    (dossier / "plan.json").write_text(json.dumps(plan, indent=1, ensure_ascii=False) + "\n")

    blocs = dossier / "blocs"  # supprimés à la fin : ce sont des extraits des vidéos
    for video, nom in noms.items():
        decouper(Path(video), blocs / nom)

    for passage in range(1, args.passages + 1):
        for config in plan["ordres"][passage]:
            for nom in sorted(noms.values()):
                sortie = dossier / f"p{passage}" / nom / f"{config}.json"
                print(f"== passage {passage}, {config}, {nom}", flush=True)
                subprocess.run([sys.executable, str(ICI / "transcrire.py"), "--config", config,  # noqa: S603
                                "--blocs", str(blocs / nom), "--sortie", str(sortie)],
                               check=True, env={**os.environ, "OMP_NUM_THREADS": "2"})

    for f in sorted(blocs.rglob("*.wav")):
        f.unlink()
    for d in sorted(blocs.glob("*")):
        d.rmdir()
    blocs.rmdir()
    plan["fin_utc"] = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")
    (dossier / "plan.json").write_text(json.dumps(plan, indent=1, ensure_ascii=False) + "\n")
    print(f"données brutes : {dossier}")
    subprocess.run([sys.executable, str(ICI / "analyser.py"), str(dossier)], check=False)  # noqa: S603


if __name__ == "__main__":
    main()

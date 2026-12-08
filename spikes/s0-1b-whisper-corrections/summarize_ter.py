"""S0-1 ter — Résume les mesures brutes (candidats Cloud, test temperature=0).

Usage :
    python summarize_ter.py cloud > results/cloud/summary.md
    python summarize_ter.py temperature > results/temperature/summary.md

Les WER sont calculés sur les références actuelles, **avant l'écoute à l'aveugle** : ils ne
servent pas à conclure (règle Cloud). Après l'écoute : `python rescore.py --rule cloud
--results results/cloud`. Ce script n'applique aucune règle.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

import jiwer
from summarize import MIN_BLOCK_S, normalize

HERE = Path(__file__).resolve().parent
VIDEOS = ("C1", "C6", "C9")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def timed(r: dict) -> list[dict]:
    return [b for b in r["blocks"] if not b["warmup"] and b["duration_s"] >= MIN_BLOCK_S]


def wer(r: dict, video: str) -> float:
    ref = (HERE / "references" / f"{video}.txt").read_text(encoding="utf-8")
    return jiwer.wer(normalize(ref), normalize(r["transcript"]))


def cpu_per_min(blocks: list[dict]) -> float:
    return 60 * sum(b["cpu_s"] for b in blocks) / sum(b["duration_s"] for b in blocks)


def cloud() -> None:
    root = HERE / "results" / "cloud"
    print("# S0-1 ter — candidats Cloud (mesures brutes résumées)\n")
    print("**WER avant l'écoute à l'aveugle : ne pas conclure.**\n")
    print(
        "| Vidéo | Configuration | CPU s / min d'audio | vCPU pour 2 flux | Temps par bloc : "
        "médiane / max (s) | Mémoire max | Processeur | WER (avant écoute) |"
    )
    print("|---|---|---|---|---|---|---|---|")
    for v in VIDEOS:
        for path in sorted((root / v).glob("*.json")):
            r = load(path)
            t = timed(r)
            cpu = cpu_per_min(t)
            el = [b["elapsed_s"] for b in t]
            print(
                f"| {v} | {r['config']} | {cpu:.1f} | {2 * cpu / 60:.2f} | "
                f"{statistics.median(el):.1f} / {max(el):.1f} | {r['peak_mem_mb']} Mo | "
                f"{r['cpu']} | {wer(r, v):.1%} |"
            )


def temperature() -> None:
    root = HERE / "results" / "temperature"
    print("# S0-1 ter — test temperature=0 (mesures brutes résumées)\n")
    print("WER sur les références actuelles (avant écoute). Aucune règle appliquée ici.\n")
    print(
        "| Vidéo | Réglage | Passage | Bloc le plus lent (s) | Médiane (s) | "
        "Segments avec température > 0 / total | WER |"
    )
    print("|---|---|---|---|---|---|---|")
    for v in VIDEOS:
        for path in sorted((root / v).glob("*.json")):
            r = load(path)
            t = timed(r)
            worst = max(t, key=lambda b: b["elapsed_s"])
            segs = [s for b in r["blocks"] for s in b["segments"]]
            hot = sum(s["temperature"] > 0 for s in segs)
            rep = r["config"].rsplit("_r", 1)[1]
            print(
                f"| {v} | {r['temperature']} | {rep} | {worst['elapsed_s']:.1f} "
                f"({worst['block']}) | {statistics.median(b['elapsed_s'] for b in t):.1f} | "
                f"{hot} / {len(segs)} | {wer(r, v):.1%} |"
            )
    print("\nTempérature des segments par bloc (réglage par défaut) :\n")
    for v in VIDEOS:
        for path in sorted((root / v).glob("*tempdefault*.json")):
            r = load(path)
            temps = [
                f"{b['block'][6:9]}:" + ",".join(f"{s['temperature']:g}" for s in b["segments"])
                for b in r["blocks"]
            ]
            print(f"- {v} {r['config']} : " + " ; ".join(temps))


if __name__ == "__main__":
    {"cloud": cloud, "temperature": temperature}[sys.argv[1]]()

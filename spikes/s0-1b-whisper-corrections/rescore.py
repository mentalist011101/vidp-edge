"""Recalcule le WER après l'écoute à l'aveugle, sans relancer Whisper.

Usage :
    python rescore.py                                         # S0-1 bis, règle Edge (S0-1)
    python rescore.py --results ../s0-1-whisper-cpu/results   # S0-1 (même format)
    python rescore.py --results results/cloud --rule cloud    # S0-1 ter, règle Cloud

Les extraits de référence viennent de `ecoute/passages.tsv` (interne) ; ce qui a été entendu
vient de la colonne `entendu` de `ecoute/ecoute.tsv` (rempli par le binôme, à l'aveugle),
reliés par `id`. Chaque réponse remplace son extrait dans la référence de la vidéo, en
mémoire (references/ n'est pas modifié) ; `?` (inaudible) laisse l'extrait tel quel.

Règles :
- `edge` (S0-1, S0-1 bis) : p95 temps/durée ≤ 0,5 ET WER ≤ 20 % sur C1 ;
- `cloud` (S0-1 ter) : WER ≤ 20 % sur C1 ; parmi ceux qui passent, le plus léger
  (moins de secondes de CPU par minute d'audio). La vitesse est rapportée, pas décisive.

Pour adopter les corrections : `--write <dossier>` écrit les références corrigées ; le
dire ensuite dans le README, avec la date et qui a écouté.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import jiwer
from summarize import DECISION_VIDEO, MAX_RATIO_P95, MAX_WER, MIN_BLOCK_S, normalize, p95

HERE = Path(__file__).resolve().parent
INAUDIBLE = "?"


def corrected_references(
    refs: Path, passages: Path, sheet: Path
) -> tuple[dict[str, str], dict[str, str], int, int, int]:
    """(références actuelles, corrigées, réponses appliquées, inaudibles, lignes vides)."""
    current = {p.stem: p.read_text(encoding="utf-8") for p in sorted(refs.glob("*.txt"))}
    corrected = dict(current)
    with passages.open(encoding="utf-8") as f:
        extract = {r["id"]: r for r in csv.DictReader(f, delimiter="\t")}
    applied = inaudible = empty = 0
    with sheet.open(encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            heard = (row.get("entendu") or "").strip()
            if not heard:
                empty += 1
                continue
            if heard == INAUDIBLE:
                inaudible += 1
                continue
            p = extract[row["id"]]
            video, old = p["video"], p["reference"]
            if corrected[video].count(old) != 1:
                raise SystemExit(f"{row['id']} : extrait introuvable ou ambigu dans {video}")
            corrected[video] = corrected[video].replace(old, heard)
            applied += 1
    return current, corrected, applied, inaudible, empty


def cpu_per_min(blocks: list[dict]) -> float | None:
    if not blocks or "cpu_s" not in blocks[0]:
        return None
    return 60 * sum(b["cpu_s"] for b in blocks) / sum(b["duration_s"] for b in blocks)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--references", type=Path, default=HERE / "references")
    parser.add_argument("--passages", type=Path, default=HERE / "ecoute" / "passages.tsv")
    parser.add_argument("--sheet", type=Path, default=HERE / "ecoute" / "ecoute.tsv")
    parser.add_argument("--rule", choices=["edge", "cloud"], default="edge")
    parser.add_argument("--write", type=Path, help="écrire les références corrigées ici")
    args = parser.parse_args()

    current, corrected, applied, inaudible, empty = corrected_references(
        args.references, args.passages, args.sheet
    )
    print(
        f"Écoute : {applied} réponse(s) appliquée(s), {inaudible} inaudible(s), "
        f"{empty} ligne(s) non remplie(s)."
    )
    if empty:
        print("**Écoute incomplète : ne pas conclure.**")
    print()
    print(
        "| Vidéo | Configuration | p95 temps/durée | CPU s / min | WER avant | WER après "
        "| Verdict après |"
    )
    print("|---|---|---|---|---|---|---|")
    passing: list[tuple[float, str]] = []
    for video_dir in sorted(p for p in args.results.iterdir() if p.is_dir()):
        video = video_dir.name
        if video not in current:
            continue
        for path in sorted(video_dir.glob("*.json")):
            r = json.loads(path.read_text(encoding="utf-8"))
            timed = [b for b in r["blocks"] if not b["warmup"] and b["duration_s"] >= MIN_BLOCK_S]
            ratio = p95([b["ratio"] for b in timed])
            cpu = cpu_per_min(timed)
            hyp = normalize(r["transcript"])
            before = jiwer.wer(normalize(current[video]), hyp)
            after = jiwer.wer(normalize(corrected[video]), hyp)
            if video != DECISION_VIDEO:
                verdict = "— (hors décision)"
            elif args.rule == "edge":
                ok = ratio <= MAX_RATIO_P95 and after <= MAX_WER
                verdict = "retenu" if ok else "non retenu"
            else:
                ok = after <= MAX_WER
                verdict = "passe (WER)" if ok else "ne passe pas"
                if ok and cpu is not None:
                    passing.append((cpu, r["config"]))
            cpu_txt = "—" if cpu is None else f"{cpu:.1f}"
            print(
                f"| {video} | {r['config']} | {ratio:.2f} | {cpu_txt} | {before:.1%} "
                f"| {after:.1%} | {verdict} |"
            )
    if args.rule == "cloud":
        if passing:
            cpu, best = min(passing)
            print(
                f"\nRègle Cloud : le plus léger parmi ceux qui passent = {best} "
                f"({cpu:.1f} s CPU/min)."
            )
        else:
            print("\nRègle Cloud : aucun candidat ne passe sur C1.")
    if args.write:
        args.write.mkdir(parents=True, exist_ok=True)
        for video, text in corrected.items():
            (args.write / f"{video}.txt").write_text(text, encoding="utf-8")
        print(f"\nRéférences corrigées écrites dans {args.write}.")


if __name__ == "__main__":
    main()

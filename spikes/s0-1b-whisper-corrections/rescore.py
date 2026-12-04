"""S0-1 bis — Recalcule WER et règle après écoute, sans relancer Whisper.

Usage :
    python rescore.py                                   # résultats de S0-1 bis
    python rescore.py --results ../s0-1-whisper-cpu/results   # ceux de S0-1 (même format)

Lit `ecoute/ecoute.tsv` : pour chaque ligne dont la colonne `entendu` est remplie,
remplace l'extrait `reference` par `entendu` dans la référence de la vidéo (en mémoire ;
references/ n'est pas modifié). Puis, pour chaque transcription enregistrée dans
`results/<vidéo>/*.json`, affiche le WER avant et après, et réapplique la règle de S0-1
(p95 temps/durée ≤ 0,5 et WER ≤ 20 % sur C1) avec les temps déjà mesurés.

Pour adopter les corrections, recopier ensuite les références corrigées
(`--write <dossier>`) et le dire dans le README, avec la date et qui a écouté.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import jiwer
from summarize import DECISION_VIDEO, MAX_RATIO_P95, MAX_WER, MIN_BLOCK_S, normalize, p95

HERE = Path(__file__).resolve().parent


def corrected_references(refs: Path, sheet: Path) -> tuple[dict[str, str], dict[str, str], int]:
    """Renvoie (références actuelles, références corrigées, nombre de corrections)."""
    current = {p.stem: p.read_text(encoding="utf-8") for p in sorted(refs.glob("*.txt"))}
    corrected = dict(current)
    applied = 0
    with sheet.open(encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            heard = (row.get("entendu") or "").strip()
            if not heard:
                continue
            video, old = row["video"], row["reference"]
            if corrected[video].count(old) != 1:
                raise SystemExit(f"{row['id']} : extrait introuvable ou ambigu dans {video}")
            corrected[video] = corrected[video].replace(old, heard)
            applied += 1
    return current, corrected, applied


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, default=HERE / "results")
    parser.add_argument("--references", type=Path, default=HERE / "references")
    parser.add_argument("--sheet", type=Path, default=HERE / "ecoute" / "ecoute.tsv")
    parser.add_argument("--write", type=Path, help="écrire les références corrigées ici")
    args = parser.parse_args()

    current, corrected, applied = corrected_references(args.references, args.sheet)
    print(f"{applied} correction(s) d'écoute appliquée(s) depuis {args.sheet.name}.\n")
    print("| Vidéo | Configuration | p95 temps/durée | WER avant | WER après | Verdict après |")
    print("|---|---|---|---|---|---|")
    for video_dir in sorted(p for p in args.results.iterdir() if p.is_dir()):
        video = video_dir.name
        if video not in current:
            continue
        for path in sorted(video_dir.glob("*.json")):
            r = json.loads(path.read_text(encoding="utf-8"))
            timed = [b for b in r["blocks"] if not b["warmup"] and b["duration_s"] >= MIN_BLOCK_S]
            ratio = p95([b["ratio"] for b in timed])
            hyp = normalize(r["transcript"])
            before = jiwer.wer(normalize(current[video]), hyp)
            after = jiwer.wer(normalize(corrected[video]), hyp)
            if video == DECISION_VIDEO:
                ok = ratio <= MAX_RATIO_P95 and after <= MAX_WER
                verdict = "retenu" if ok else "non retenu"
            else:
                verdict = "— (hors décision)"
            print(
                f"| {video} | {r['config']} | {ratio:.2f} | {before:.1%} | {after:.1%} "
                f"| {verdict} |"
            )
    if args.write:
        args.write.mkdir(parents=True, exist_ok=True)
        for video, text in corrected.items():
            (args.write / f"{video}.txt").write_text(text, encoding="utf-8")
        print(f"\nRéférences corrigées écrites dans {args.write}.")


if __name__ == "__main__":
    main()

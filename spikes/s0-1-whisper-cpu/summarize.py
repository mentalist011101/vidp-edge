"""S0-1 — Résume les résultats et applique la règle de décision écrite dans README.md.

Usage :
    python summarize.py --results results/ --references references/

Attend `results/<vidéo>/<configuration>.json` (écrits par bench.py). La référence d'une
vidéo est `references/<vidéo>.txt` si ce fichier existe, sinon `references/reference.txt`.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

import jiwer
from num2words import num2words

# Règle de décision (README.md, écrite avant le test) :
# p95 du rapport temps / durée ≤ 0,5  ET  WER ≤ 20 %, appliquée à la vidéo C1 seulement.
MAX_RATIO_P95 = 0.5
MAX_WER = 0.20
DECISION_VIDEO = "C1"
# La règle porte sur des blocs de 30 s : le dernier bloc, plus court (reste du découpage),
# est exclu des statistiques de temps mais son texte compte dans le WER.
MIN_BLOCK_S = 29.0

BASE_NORMALIZE = jiwer.Compose(
    [
        jiwer.ToLowerCase(),
        # Apostrophes et traits d'union deviennent des espaces : « l'agence » → « l agence ».
        jiwer.SubstituteRegexes({r"[’'\-]": " "}),
        jiwer.RemovePunctuation(),
        jiwer.RemoveMultipleSpaces(),
        jiwer.Strip(),
    ]
)


def numbers_to_words(text: str) -> str:
    """Écrit les nombres en lettres, en français : « 2,3 » → « deux virgule trois ».

    Whisper écrit les nombres en chiffres alors que la référence est le texte prononcé.
    """

    def repl(m: re.Match[str]) -> str:
        whole, frac = m.group(1), m.group(2)
        words = num2words(int(whole), lang="fr")
        if frac:
            words += " virgule " + num2words(int(frac), lang="fr")
        return f" {words} "

    return re.sub(r"(\d+)(?:[,.](\d+))?", repl, text)


def normalize(text: str, with_numbers: bool) -> str:
    return BASE_NORMALIZE(numbers_to_words(text) if with_numbers else text)


def p95(values: list[float]) -> float:
    """95e percentile (interpolation linéaire)."""
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[94]


def reference_for(video: str, refs: Path) -> str:
    own = refs / f"{video}.txt"
    return (own if own.exists() else refs / "reference.txt").read_text(encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, default=Path("results"))
    parser.add_argument("--references", type=Path, default=Path("references"))
    args = parser.parse_args()

    out: list[str] = []
    languages: list[str] = []
    for video_dir in sorted(p for p in args.results.iterdir() if p.is_dir()):
        video = video_dir.name
        reference = reference_for(video, args.references)
        in_decision = video == DECISION_VIDEO
        out += [
            f"### {video}" + ("" if in_decision else " (robustesse, hors décision)"),
            "",
            "| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max | WER "
            "| WER sans conversion des nombres | Mémoire max | Verdict |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        languages += [
            f"### {video}",
            "",
            "| Configuration | Langue détectée par bloc (probabilité) |",
            "|---|---|",
        ]
        for path in sorted(video_dir.glob("*.json")):
            r = json.loads(path.read_text(encoding="utf-8"))
            timed = [b for b in r["blocks"] if not b["warmup"] and b["duration_s"] >= MIN_BLOCK_S]
            ratios = [b["ratio"] for b in timed]
            wer = jiwer.wer(normalize(reference, True), normalize(r["transcript"], True))
            wer_raw = jiwer.wer(normalize(reference, False), normalize(r["transcript"], False))
            ok = p95(ratios) <= MAX_RATIO_P95 and wer <= MAX_WER
            verdict = ("retenu" if ok else "non retenu") if in_decision else "—"
            out.append(
                f"| {r['config']} | {len(ratios)} | {statistics.median(ratios):.2f} | "
                f"{p95(ratios):.2f} | {max(ratios):.2f} | {wer:.1%} | {wer_raw:.1%} | "
                f"{r['peak_mem_mb']} Mo | {verdict} |"
            )
            langs = " ".join(f"{b['language']} ({b['language_prob']:.2f})" for b in r["blocks"])
            languages.append(f"| {r['config']} | {langs} |")
        out.append("")
        languages.append("")

    print("\n".join(out))
    print(
        f"Règle : p95 temps/durée ≤ {MAX_RATIO_P95} et WER ≤ {MAX_WER:.0%}, sur "
        f"{DECISION_VIDEO}. Chauffe (premier bloc) et blocs de moins de {MIN_BLOCK_S:.0f} s "
        "exclus des temps. WER : minuscules, ponctuation retirée, nombres écrits en lettres.\n"
    )
    print("## Langue détectée par bloc\n")
    print("\n".join(languages))


if __name__ == "__main__":
    main()

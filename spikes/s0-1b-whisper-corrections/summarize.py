"""S0-1 bis — Résume les résultats et applique la règle de S0-1 (inchangée).

Usage :
    python summarize.py --results results/ --references references/

Même normalisation et mêmes exclusions que S0-1 (spikes/s0-1-whisper-cpu/summarize.py,
commit 95e5189) : minuscules, ponctuation retirée, nombres en lettres ; chauffe et dernier
bloc incomplet exclus des temps.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
from pathlib import Path

import jiwer
from num2words import num2words

# Règle de S0-1 : p95 du rapport temps / durée ≤ 0,5 ET WER ≤ 20 %, sur C1 seulement.
MAX_RATIO_P95 = 0.5
MAX_WER = 0.20
DECISION_VIDEO = "C1"
MIN_BLOCK_S = 29.0

BASE_NORMALIZE = jiwer.Compose(
    [
        jiwer.ToLowerCase(),
        jiwer.SubstituteRegexes({r"[’'\-]": " "}),
        jiwer.RemovePunctuation(),
        jiwer.RemoveMultipleSpaces(),
        jiwer.Strip(),
    ]
)


def numbers_to_words(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        words = num2words(int(m.group(1)), lang="fr")
        if m.group(2):
            words += " virgule " + num2words(int(m.group(2)), lang="fr")
        return f" {words} "

    return re.sub(r"(\d+)(?:[,.](\d+))?", repl, text)


def normalize(text: str, with_numbers: bool = True) -> str:
    return BASE_NORMALIZE(numbers_to_words(text) if with_numbers else text)


def p95(values: list[float]) -> float:
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[94]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, default=Path("results"))
    parser.add_argument("--references", type=Path, default=Path("references"))
    args = parser.parse_args()

    out: list[str] = []
    languages: list[str] = []
    passing: list[tuple[float, str]] = []
    for video_dir in sorted(p for p in args.results.iterdir() if p.is_dir()):
        video = video_dir.name
        ref_path = args.references / f"{video}.txt"
        if not ref_path.exists():
            continue  # pas une vidéo (ex. results/threads)
        reference = ref_path.read_text(encoding="utf-8")
        in_decision = video == DECISION_VIDEO
        out += [
            f"### {video}" + ("" if in_decision else " (robustesse, hors décision)"),
            "",
            "| Configuration | Blocs mesurés | Médiane temps/durée | p95 | Max "
            "| CPU s / min d'audio | WER | WER sans conversion des nombres | Mémoire max "
            "| Verdict |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        languages += [
            f"### {video}",
            "",
            "| Configuration | Langue imposée par bloc (p_fr / p_en) ; [détection libre] |",
            "|---|---|",
        ]
        for path in sorted(video_dir.glob("*.json")):
            r = json.loads(path.read_text(encoding="utf-8"))
            timed = [b for b in r["blocks"] if not b["warmup"] and b["duration_s"] >= MIN_BLOCK_S]
            ratios = [b["ratio"] for b in timed]
            cpu_per_min = 60 * sum(b["cpu_s"] for b in timed) / sum(b["duration_s"] for b in timed)
            wer = jiwer.wer(normalize(reference), normalize(r["transcript"]))
            wer_raw = jiwer.wer(normalize(reference, False), normalize(r["transcript"], False))
            ok = p95(ratios) <= MAX_RATIO_P95 and wer <= MAX_WER
            if in_decision and ok:
                passing.append((wer, r["config"]))
            verdict = ("retenu" if ok else "non retenu") if in_decision else "—"
            out.append(
                f"| {r['config']} | {len(ratios)} | {statistics.median(ratios):.2f} | "
                f"{p95(ratios):.2f} | {max(ratios):.2f} | {cpu_per_min:.1f} | {wer:.1%} | "
                f"{wer_raw:.1%} | {r['peak_mem_mb']} Mo | {verdict} |"
            )
            langs = " ".join(
                f"{b['language']} ({b['p_fr']:.2f}/{b['p_en']:.2f})"
                + ("" if b["free_language"] == b["language"] else f" [{b['free_language']}]")
                for b in r["blocks"]
            )
            languages.append(f"| {r['config']} | {langs} |")
        out.append("")
        languages.append("")

    print("\n".join(out))
    print(
        f"Règle (S0-1, inchangée) : p95 temps/durée ≤ {MAX_RATIO_P95} et WER ≤ {MAX_WER:.0%}, "
        f"sur {DECISION_VIDEO}. Temps = détection de langue + transcription. Chauffe et blocs "
        f"de moins de {MIN_BLOCK_S:.0f} s exclus des temps. CPU = utilisateur + système.\n"
    )
    if passing:
        wer, best = min(passing)
        print(
            f"**Verdict** : configurations qui passent sur C1 : "
            f"{', '.join(c for _, c in sorted(passing))} ; retenue (la plus précise) : "
            f"**{best}** (WER {wer:.1%}).\n"
        )
    else:
        print("**Verdict** : aucune configuration ne passe la règle sur C1.\n")
    print("## Langue par bloc\n")
    print("\n".join(languages))


if __name__ == "__main__":
    main()

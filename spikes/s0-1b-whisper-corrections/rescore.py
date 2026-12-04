"""Recalcule le WER après l'écoute à l'aveugle, sans relancer Whisper.

Usage :
    python rescore.py                                         # S0-1 bis, règle Edge (S0-1)
    python rescore.py --results ../s0-1-whisper-cpu/results   # S0-1 (même format)
    python rescore.py --rule cloud                            # S0-1 ter, règle Cloud complétée
        # (par défaut : results/cloud_reps pour les 5 passages de C1, puis results/cloud
        #  pour C6 et C9 ; une vidéo déjà vue dans un dossier précédent est ignorée)

Écoute : les extraits de référence viennent de `ecoute/passages.tsv` (interne) ; ce qui a
été entendu vient de la colonne `entendu` de `ecoute/ecoute.tsv` (rempli par le binôme, à
l'aveugle), reliés par `id`. Chaque réponse remplace son extrait dans la référence de la
vidéo, en mémoire (references/ n'est pas modifié). Une réponse « ? » (inaudible) remplace
l'extrait par le **texte écrit d'origine** (règle complétée le 2026-12-04).

Règles :
- `edge` (S0-1, S0-1 bis) : p95 temps/durée ≤ 0,5 ET WER ≤ 20 % sur C1, pour un passage ;
- `cloud` (S0-1 ter, complétée) : WER de décision = médiane des passages de C1 (5 prévus),
  ≤ 20 % ; parmi ceux qui passent, le plus léger (moins de secondes de CPU par minute
  d'audio, médiane des passages). Min et max rapportés ; signalé si l'intervalle contient 20 %.

Les fonctions de calcul n'utilisent que la bibliothèque standard (testées dans
tests/spikes/test_rescore.py) ; jiwer et num2words ne sont chargés que pour le WER.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
INAUDIBLE = "?"
MAX_WER = 0.20  # même seuil que summarize.MAX_WER (règle de S0-1, inchangée)
PASS_SUFFIX = re.compile(r"_r\d+$")
CLOUD_PASSES = 5  # règle Cloud complétée : 5 passages sur C1


@dataclass
class ListeningStats:
    """Réponses d'écoute appliquées, par vidéo."""

    heard: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    inaudible: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    empty: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    @property
    def complete(self) -> bool:
        return not any(self.empty.values())


def apply_listening(
    references: dict[str, str], passages: list[dict], answers: dict[str, str]
) -> tuple[dict[str, str], ListeningStats]:
    """Applique les réponses d'écoute aux références (copie) et compte par vidéo.

    `passages` : lignes de passages.tsv (id, video, reference, texte_ecrit) ;
    `answers` : id → contenu de la colonne `entendu`.
    """
    corrected = dict(references)
    stats = ListeningStats()
    for p in passages:
        video, old = p["video"], p["reference"]
        heard = (answers.get(p["id"]) or "").strip()
        if not heard:
            stats.empty[video] += 1
            continue
        if heard == INAUDIBLE:
            new = p["texte_ecrit"]
            stats.inaudible[video] += 1
        else:
            new = heard
            stats.heard[video] += 1
        if corrected[video].count(old) != 1:
            raise ValueError(f"{p['id']} : extrait introuvable ou ambigu dans {video}")
        corrected[video] = corrected[video].replace(old, new)
    return corrected, stats


def config_name(stem: str) -> str:
    """Nom de configuration sans le numéro de passage : medium_beam5_r3 → medium_beam5."""
    return PASS_SUFFIX.sub("", stem)


def spread(values: list[float]) -> tuple[float, float, float]:
    """(médiane, min, max)."""
    return statistics.median(values), min(values), max(values)


def straddles(low: float, high: float, threshold: float = MAX_WER) -> bool:
    """Vrai si l'intervalle [low, high] contient le seuil."""
    return low <= threshold <= high


def cloud_choice(candidates: dict[str, tuple[float, float]]) -> str | None:
    """Règle Cloud : `candidates` = config → (WER médian, s CPU par min). Le plus léger
    parmi ceux dont le WER médian ≤ 20 %, ou None si aucun ne passe."""
    passing = {c: cpu for c, (wer, cpu) in candidates.items() if wer <= MAX_WER}
    return min(passing, key=passing.get) if passing else None


def read_tsv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def main() -> None:
    import jiwer
    from summarize import DECISION_VIDEO, MAX_RATIO_P95, MIN_BLOCK_S, normalize, p95

    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, action="append", help="répétable")
    parser.add_argument("--references", type=Path, default=HERE / "references")
    parser.add_argument("--passages", type=Path, default=HERE / "ecoute" / "passages.tsv")
    parser.add_argument("--sheet", type=Path, default=HERE / "ecoute" / "ecoute.tsv")
    parser.add_argument("--rule", choices=["edge", "cloud"], default="edge")
    parser.add_argument("--write", type=Path, help="écrire les références corrigées ici")
    args = parser.parse_args()
    roots = args.results or (
        [HERE / "results" / "cloud_reps", HERE / "results" / "cloud"]
        if args.rule == "cloud"
        else [HERE / "results"]
    )

    current = {p.stem: p.read_text(encoding="utf-8") for p in sorted(args.references.glob("*.txt"))}
    answers = {r["id"]: r.get("entendu", "") for r in read_tsv(args.sheet)}
    corrected, stats = apply_listening(current, read_tsv(args.passages), answers)
    for video in sorted(current):
        print(
            f"Écoute {video} : {stats.heard[video]} réponse(s), {stats.inaudible[video]} « ? » "
            f"(texte écrit d'origine), {stats.empty[video]} non remplie(s)."
        )
    if not stats.complete:
        print("**Écoute incomplète : ne pas conclure.**")
    print()
    print(
        "| Vidéo | Configuration | Passages | p95 temps/durée (médiane) | CPU s / min (médiane) "
        "| WER avant (médiane) | WER après : médiane [min–max] | Verdict après |"
    )
    print("|---|---|---|---|---|---|---|---|")

    seen: set[str] = set()
    candidates: dict[str, tuple[float, float]] = {}
    notes: list[str] = []
    for root in roots:
        if not root.is_dir():
            notes.append(f"{root} absent : ignoré.")
            continue
        videos_here = set()
        for video_dir in sorted(p for p in root.iterdir() if p.is_dir()):
            video = video_dir.name
            if video not in current:
                continue
            if video in seen:
                notes.append(
                    f"{video} de {root.name}/ ignoré (déjà traité dans un dossier précédent)."
                )
                continue
            videos_here.add(video)
            groups: dict[str, list[dict]] = defaultdict(list)
            for path in sorted(video_dir.glob("*.json")):
                r = json.loads(path.read_text(encoding="utf-8"))
                groups[config_name(path.stem)].append(r)
            for config, runs in sorted(groups.items()):
                ratios, cpus, before, after = [], [], [], []
                for r in runs:
                    t = [
                        b for b in r["blocks"] if not b["warmup"] and b["duration_s"] >= MIN_BLOCK_S
                    ]
                    ratios.append(p95([b["ratio"] for b in t]))
                    if "cpu_s" in t[0]:
                        cpus.append(
                            60 * sum(b["cpu_s"] for b in t) / sum(b["duration_s"] for b in t)
                        )
                    hyp = normalize(r["transcript"])
                    before.append(jiwer.wer(normalize(current[video]), hyp))
                    after.append(jiwer.wer(normalize(corrected[video]), hyp))
                med, low, high = spread(after)
                cpu = statistics.median(cpus) if cpus else None
                if video != DECISION_VIDEO:
                    verdict = "— (hors décision)"
                elif args.rule == "edge":
                    if len(runs) == 1:
                        ok = ratios[0] <= MAX_RATIO_P95 and after[0] <= MAX_WER
                        verdict = "retenu" if ok else "non retenu"
                    else:
                        verdict = "— (règle Edge : un passage)"
                elif len(runs) < CLOUD_PASSES:
                    verdict = f"— ({len(runs)} passage(s) sur {CLOUD_PASSES} : pas de décision)"
                else:
                    verdict = "passe (WER médian)" if med <= MAX_WER else "ne passe pas"
                    if straddles(low, high):
                        verdict += " ; l'intervalle min–max contient 20 %"
                    if cpu is not None:
                        candidates[config] = (med, cpu)
                cpu_txt = "—" if cpu is None else f"{cpu:.1f}"
                print(
                    f"| {video} | {config} | {len(runs)} | {statistics.median(ratios):.2f} "
                    f"| {cpu_txt} | {statistics.median(before):.1%} "
                    f"| {med:.1%} [{low:.1%}–{high:.1%}] | {verdict} |"
                )
        seen |= videos_here
    for note in notes:
        print(f"\n{note}")
    if args.rule == "cloud":
        if not candidates:
            print(f"\nRègle Cloud : pas de décision ({CLOUD_PASSES} passages de C1 requis).")
        else:
            best = cloud_choice(candidates)
            print(
                "\nRègle Cloud : "
                + (
                    f"le plus léger parmi ceux qui passent = {best}."
                    if best
                    else "aucun candidat ne passe sur C1."
                )
            )
        if not stats.complete:
            print("(Calcul indicatif : écoute incomplète.)")
    if args.write:
        args.write.mkdir(parents=True, exist_ok=True)
        for video, text in corrected.items():
            (args.write / f"{video}.txt").write_text(text, encoding="utf-8")
        print(f"\nRéférences corrigées écrites dans {args.write}.")


if __name__ == "__main__":
    main()

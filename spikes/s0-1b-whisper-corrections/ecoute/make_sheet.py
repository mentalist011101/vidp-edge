"""Génère la fiche d'écoute (ecoute/FICHE.md) à partir de ecoute/ecoute.tsv.

Usage :
    python ecoute/make_sheet.py

Pour chaque passage douteux : horodatage dans la vidéo (d'après la transcription medium,
langue française imposée, ecoute/diag/<vidéo>.json), référence actuelle, texte écrit
d'origine, et les passages correspondants des transcriptions medium et small (faisceau 5,
résultats de S0-1 bis). Le rapprochement est approximatif (recherche de la fenêtre de mots
la plus ressemblante) : l'horodatage sert à retrouver le passage, pas à le mesurer.
"""

from __future__ import annotations

import csv
import difflib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parent
SMALL_CONFIG = "small_beam5"
MARGIN_WORDS = 0  # la cible contient déjà le contexte
MIN_SCORE = 0.5  # en dessous : passage absent de la transcription
BLOCK_S = 30.0
CONTEXT_WORDS = 4  # mots de la référence ajoutés autour d'un extrait pour le retrouver


def words(text: str) -> list[str]:
    return re.findall(r"[\w'’-]+", text)


def key(word: str) -> str:
    return re.sub(r"[^\w]", "", word.lower())


def best_window(target: list[str], hyp: list[str]) -> tuple[int, int, float]:
    """Indices [début, fin) de la fenêtre de `hyp` la plus proche de `target`."""
    tk = [key(w) for w in target]
    hk = [key(w) for w in hyp]
    best = (0, 0, 0.0)
    n = len(tk)
    for size in range(max(1, n - 3), n + 4):
        for i in range(0, max(1, len(hk) - size + 1)):
            score = difflib.SequenceMatcher(None, tk, hk[i : i + size]).ratio()
            if score > best[2]:
                best = (i, i + size, score)
    return best


def search_target(reference: str, passage: str) -> list[str]:
    """L'extrait et quelques mots de la référence autour : un extrait court seul est ambigu."""
    i = reference.index(passage)
    before = words(reference[:i])[-CONTEXT_WORDS:]
    after = words(reference[i + len(passage) :])[:CONTEXT_WORDS]
    return before + words(passage) + after


def excerpt(hyp: list[str], start: int, end: int) -> str:
    a, b = max(0, start - MARGIN_WORDS), min(len(hyp), end + MARGIN_WORDS)
    return " ".join(hyp[a:b])


def mmss(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def main() -> None:
    with (HERE / "ecoute.tsv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))

    out = [
        "# Fiche d'écoute — références de WER (S0-1 et S0-1 bis)",
        "",
        "Générée par `ecoute/make_sheet.py`. **But** : vérifier à l'oreille ce qui a vraiment été "
        "dit dans les passages où la référence est douteuse. Les références ont été corrigées "
        "sans écoute (S0-1) ; une erreur de référence compte comme une erreur du modèle.",
        "",
        "**Comment faire**",
        "1. Ouvrir la vidéo (dossier Drive des vidéos de test, voir `donnees/videos/` ; "
        "vérifier son SHA-256) et aller à l'horodatage indiqué (± 5 s : il vient d'une "
        "transcription automatique).",
        "2. Écouter le passage, deux fois si besoin, **sans regarder d'abord les transcriptions**.",
        "3. Écrire ce qui est entendu, mot pour mot (hésitations et reprises comprises), dans la "
        "colonne `entendu` de `ecoute/ecoute.tsv`, pour la même ligne (`id`). Laisser vide si la "
        "référence actuelle est exacte. Écrire `?` si c'est inaudible.",
        "4. Lancer `python rescore.py` (et `python rescore.py --results "
        "../s0-1-whisper-cpu/results` pour S0-1) : le WER est recalculé à partir des "
        "transcriptions enregistrées, sans relancer Whisper.",
        "",
        "Statut : **corrigé** = la référence s'écarte déjà du texte écrit (correction faite sans "
        "écoute) ; **laissé** = la référence suit le texte écrit, mais les modèles entendent "
        "autre chose.",
        "",
    ]
    for video in ("C1", "C6", "C9"):
        segs = json.loads((HERE / "diag" / f"{video}.json").read_text(encoding="utf-8"))
        med_words: list[str] = []
        med_time: list[float] = []
        for seg in segs:
            for w in words(seg["text"]):
                med_words.append(w)
                med_time.append(seg["start"])
        reference = (SPIKE / "references" / f"{video}.txt").read_text(encoding="utf-8")
        small = json.loads(
            (SPIKE / "results" / video / f"{SMALL_CONFIG}.json").read_text(encoding="utf-8")
        )
        out += [
            f"## {video}",
            "",
            "| id | Heure (vidéo) | Statut | Référence actuelle | Texte écrit d'origine "
            "| medium (fr imposé) | small, faisceau 5 (S0-1 bis) |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in (r for r in rows if r["video"] == video):
            target = search_target(reference, r["reference"])
            a, b, _ = best_window(target, med_words)
            # small : on ne cherche que dans les blocs autour de l'heure trouvée dans medium
            b0 = int(med_time[a] // BLOCK_S)
            near = small["blocks"][max(0, b0 - 1) : b0 + 2]
            small_words = words(" ".join(blk["text"] for blk in near))
            sa, sb, score = best_window(target, small_words)
            small_text = (
                excerpt(small_words, sa, sb)
                if score >= MIN_SCORE
                else "(absent de la transcription small)"
            )
            out.append(
                f"| {r['id']} | {mmss(med_time[a])} | {r['statut']} | {r['reference']} "
                f"| {r['texte_ecrit']} | {excerpt(med_words, a, b)} "
                f"| {small_text} |"
            )
        out.append("")
    (HERE / "FICHE.md").write_text("\n".join(out), encoding="utf-8")
    print(f"{HERE / 'FICHE.md'} : {len(rows)} passages")


if __name__ == "__main__":
    main()

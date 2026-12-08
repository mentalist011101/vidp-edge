"""S0-1 — Construit les références de WER à partir du texte de lecture (S0-6).

Usage :
    python make_references.py texte-lecture.md references/

Écrit :
- references/reference.txt : les mots à prononcer (titre, « Fin du script », balises HTML
  et marques Markdown retirés) ;
- references/<vidéo>.txt : la même chose, corrigée des écarts entre le texte écrit et ce
  qui a vraiment été lu dans cette vidéo (liste ci-dessous, justifiée dans README.md).

Un écart n'est corrigé que si deux transcriptions indépendantes (small avec détection de
langue ; medium avec langue imposée) s'accordent dessus et qu'il ne s'explique pas par une
confusion de sons. Les cas douteux restent tels qu'écrits.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Coquille du texte source : les lecteurs prononcent « versions plus ».
COMMON = [("deux version splus légères", "deux versions plus légères")]

ADJUSTMENTS: dict[str, list[tuple[str, str]]] = {
    "C1": [
        ("quatre cent vingt pixels", "quatre cent quatre-vingts pixels"),
        (
            "Enfin, il faut mesurer tout cela avec précision. On relève",
            "Enfin, pour mesurer tout cela avec précision, on relève",
        ),
        ("serait coûteux car la connexion", "serait coûteux quand la connexion"),
    ],
    "C6": [
        ("illustrer tout ceci", "illustrer ceci"),
        ("comme des lettres", "comme les lettres"),
        (
            "Enfin, il faut mesurer tout cela avec précision. On relève",
            "Enfin, pour mesurer tout cela avec précision, on relève",
        ),
    ],
    "C9": [
        ("présenter un projet scolaire", "présenter notre projet scolaire"),
        ("système d'analyse vidéo", "système d'analyse des vidéos"),
        ("quatre cent vingt pixels", "quatre cent quatre-vingts pixels"),
        ("Seul l'essentiel", "L'essentiel"),
        ("comme des lettres", "comme les lettres"),
        ("tout doit redémarrer", "tout doit être redémarré"),
        ("On relève la latence", "On retrouve, on relève la latence"),
    ],
}


def spoken_words(markdown: str) -> str:
    lines = []
    for raw in markdown.splitlines():
        line = raw.strip()
        if line.startswith(("#", ">")):  # titre, « Fin du script »
            continue
        line = re.sub(r"<[^>]+>", " ", line)  # balises HTML
        line = line.replace("```", "")  # marque de code Markdown
        line = re.sub(r"^-\s+", "", line)  # puces de liste
        line = line.replace("/", ". ")  # « attention/Thank you » : deux phrases lues
        line = re.sub(r"\s+([.,:;!?])", r"\1", line)
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines) + "\n"


def apply(text: str, edits: list[tuple[str, str]]) -> str:
    for old, new in edits:
        if text.count(old) != 1:
            raise SystemExit(f"Correction introuvable ou ambiguë : {old!r}")
        text = text.replace(old, new)
    return text


def main() -> None:
    source, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    written = spoken_words(source.read_text(encoding="utf-8"))
    (out / "reference.txt").write_text(written, encoding="utf-8")
    for video, edits in ADJUSTMENTS.items():
        (out / f"{video}.txt").write_text(apply(written, COMMON + edits), encoding="utf-8")


if __name__ == "__main__":
    main()

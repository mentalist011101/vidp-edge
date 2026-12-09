"""Sensibilité du résultat de S0-1 ter au nettoyage de la fiche d'écoute (rapport seulement).

La règle Cloud n'est pas modifiée : ce script recalcule le WER médian des 5 passages de C1
pour medium et large-v3-turbo, avec la fiche nettoyée (`ecoute/ecoute.tsv`) puis en
remettant certaines réponses telles que le binôme les a écrites (`ecoute/ecoute-brut.tsv`,
colonne `entendu` encodée en Windows-1252, décodée sans autre changement).

Cas :
    a) fiche nettoyée (résultat retenu) ;
    b) C1-02 sans « on relève » rétabli ;
    c) C1-03 et C1-06 avec les mots hors passage du binôme (comptés deux fois) ;
    d) b et c ensemble.

Usage : python sensitivity.py > results/cloud_reps/sensibilite-ecoute.md
"""

from __future__ import annotations

import json
from pathlib import Path

import jiwer
from rescore import HERE, MAX_WER, apply_listening, read_tsv
from summarize import normalize

RAW_ENCODING = "cp1252"
VIDEO = "C1"
MODELS = ["large-v3-turbo_beam5", "medium_beam5"]
CASES = {
    "a) fiche nettoyée": [],
    "b) C1-02 sans « on relève »": ["C1-02"],
    "c) C1-03 et C1-06 tels qu'écrits": ["C1-03", "C1-06"],
    "d) b et c ensemble": ["C1-02", "C1-03", "C1-06"],
}


def read_raw(path: Path) -> dict[str, str]:
    """id → colonne `entendu` du fichier brut (Windows-1252, CRLF)."""
    lines = path.read_bytes().decode(RAW_ENCODING).splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"), strict=True)) for line in lines[1:] if line]
    return {r["id"]: r["entendu"] for r in rows}


def main() -> None:
    references = {
        p.stem: p.read_text(encoding="utf-8") for p in (HERE / "references").glob("*.txt")
    }
    passages = read_tsv(HERE / "ecoute" / "passages.tsv")
    clean = {r["id"]: r["entendu"] for r in read_tsv(HERE / "ecoute" / "ecoute.tsv")}
    raw = read_raw(HERE / "ecoute" / "ecoute-brut.tsv")
    runs = {
        m: [
            json.loads(p.read_text(encoding="utf-8"))["transcript"]
            for p in sorted((HERE / "results" / "cloud_reps" / VIDEO).glob(f"{m}_r*.json"))
        ]
        for m in MODELS
    }

    print(
        "| Cas | Réponses remplacées (texte brut) | Modèle | Erreurs (passage médian) "
        "| Mots de référence | WER médian [min–max] | Verdict |"
    )
    print("|---|---|---|---|---|---|---|")
    for case, ids in CASES.items():
        answers = clean | {i: raw[i] for i in ids}
        corrected, _ = apply_listening(references, passages, answers)
        ref = normalize(corrected[VIDEO])
        shown = " ; ".join(f"{i} : « {raw[i]} »" for i in ids) or "—"
        for model in MODELS:
            scores = []
            for hyp in runs[model]:
                o = jiwer.process_words(ref, normalize(hyp))
                errors = o.substitutions + o.deletions + o.insertions
                words = o.hits + o.substitutions + o.deletions
                scores.append((errors / words, errors, words))
            wer, errors, words = sorted(scores)[len(scores) // 2]
            low, high = min(s[0] for s in scores), max(s[0] for s in scores)
            verdict = "passe" if wer <= MAX_WER else "ne passe pas"
            print(
                f"| {case} | {shown} | {model} | {errors} | {words} "
                f"| {wer:.1%} [{low:.1%}–{high:.1%}] | {verdict} |"
            )


if __name__ == "__main__":
    main()

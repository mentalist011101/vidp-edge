"""Tests de la logique de rescore.py (S0-1 ter) : règle du « ? », médiane, règle Cloud.

N'utilise que la bibliothèque standard : rescore.py ne charge jiwer qu'au calcul du WER.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "spikes" / "s0-1b-whisper-corrections" / "rescore.py"
spec = importlib.util.spec_from_file_location("rescore", SCRIPT)
rescore = importlib.util.module_from_spec(spec)
sys.modules["rescore"] = rescore  # requis par dataclass avant exécution
spec.loader.exec_module(rescore)

REFS = {
    "C1": "une autre en quatre cent quatre-vingts pixels de hauteur. Avec un débit de cinq.",
    "C6": "comme les lettres dans une boîte.",
}
PASSAGES = [
    {
        "id": "C1-01",
        "video": "C1",
        "reference": "une autre en quatre cent quatre-vingts pixels",
        "texte_ecrit": "une autre en quatre cent vingt pixels",
    },
    {
        "id": "C1-06",
        "video": "C1",
        "reference": "Avec un débit de cinq",
        "texte_ecrit": "Avec un débit de cinq",
    },
    {
        "id": "C6-02",
        "video": "C6",
        "reference": "comme les lettres",
        "texte_ecrit": "comme des lettres",
    },
]


def test_heard_answer_replaces_reference_excerpt():
    answers = {"C1-01": "une autre en quatre cent vingt pixels"}
    corrected, stats = rescore.apply_listening(REFS, PASSAGES, answers)
    assert corrected["C1"].startswith("une autre en quatre cent vingt pixels de hauteur")
    assert stats.heard["C1"] == 1
    assert REFS["C1"].startswith(
        "une autre en quatre cent quatre-vingts"
    )  # copie, pas d'effet de bord


def test_question_mark_falls_back_to_written_text():
    corrected, stats = rescore.apply_listening(REFS, PASSAGES, {"C6-02": "?"})
    assert corrected["C6"] == "comme des lettres dans une boîte."
    assert stats.inaudible["C6"] == 1
    assert stats.heard["C6"] == 0


def test_empty_answers_are_counted_and_make_listening_incomplete():
    _, stats = rescore.apply_listening(REFS, PASSAGES, {"C1-01": "x", "C1-06": " ", "C6-02": "?"})
    assert stats.empty["C1"] == 1
    assert not stats.complete
    _, stats = rescore.apply_listening(REFS, PASSAGES, {"C1-01": "x", "C1-06": "y", "C6-02": "?"})
    assert stats.complete


def test_missing_excerpt_is_an_error():
    bad = [dict(PASSAGES[0], reference="absent du texte")]
    with pytest.raises(ValueError):
        rescore.apply_listening(REFS, bad, {"C1-01": "x"})


def test_config_name_strips_pass_number():
    assert rescore.config_name("medium_beam5_r3") == "medium_beam5"
    assert rescore.config_name("large-v3-turbo_beam5") == "large-v3-turbo_beam5"


def test_spread_uses_median_of_passes():
    assert rescore.spread([0.25, 0.18, 0.19, 0.30, 0.17]) == (0.19, 0.17, 0.30)


def test_straddles_threshold():
    assert rescore.straddles(0.18, 0.21)
    assert not rescore.straddles(0.15, 0.19)


def test_cloud_choice_takes_lightest_passing_candidate():
    assert rescore.cloud_choice({"medium": (0.19, 88.0), "turbo": (0.18, 103.0)}) == "medium"
    assert rescore.cloud_choice({"medium": (0.21, 88.0), "turbo": (0.19, 103.0)}) == "turbo"
    assert rescore.cloud_choice({"medium": (0.21, 88.0), "turbo": (0.22, 103.0)}) is None


# --- Frontières du passage, sur le fichier d'écoute réel (ecoute/ecoute.tsv) ---------------
# rescore.py remplace exactement l'extrait de la référence par la réponse d'écoute. Si la
# réponse déborde sur le texte voisin (« cinq mégabits » alors que « mégabits par seconde »
# suit déjà l'extrait), le mot est compté deux fois. Contrôle : un mot que la réponse ajoute
# par rapport à l'extrait ne doit pas se trouver parmi les mots voisins de l'extrait (4 avant,
# 4 après). Le « s » final est ignoré (« secondes » = « seconde »).

SPIKE = SCRIPT.parent
WORD = re.compile(r"[\w']+")
CONTEXT_WORDS = 4


def _words(text: str) -> list[str]:
    return [w.removesuffix("s") for w in WORD.findall(text.lower())]


def _boundary_duplicates(reference: str, old: str, new: str) -> set[str]:
    """Mots ajoutés par `new` (par rapport à `old`) déjà présents juste autour de `old`."""
    start = reference.index(old)
    neighbours = set(_words(reference[:start])[-CONTEXT_WORDS:])
    neighbours |= set(_words(reference[start + len(old) :])[:CONTEXT_WORDS])
    added = Counter(_words(new)) - Counter(_words(old))
    return set(added) & neighbours


# Réponses du binôme qui débordaient, prises dans le fichier brut (Windows-1252, tel que reçu).
OVERFLOW_IDS = ["C1-03", "C1-06", "C6-04"]


def _raw_answers() -> dict[str, str]:
    lines = (SPIKE / "ecoute" / "ecoute-brut.tsv").read_bytes().decode("cp1252").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"), strict=True)) for line in lines[1:] if line]
    return {r["id"]: r["entendu"] for r in rows}


def _real_inputs() -> tuple[dict[str, str], list[dict], dict[str, str]]:
    references = {
        p.stem: p.read_text(encoding="utf-8") for p in (SPIKE / "references").glob("*.txt")
    }
    passages = rescore.read_tsv(SPIKE / "ecoute" / "passages.tsv")
    sheet = rescore.read_tsv(SPIKE / "ecoute" / "ecoute.tsv")
    return references, passages, {r["id"]: r["entendu"].strip() for r in sheet}


def test_boundary_check_detects_overflowing_answers():
    references, passages, _ = _real_inputs()
    by_id = {p["id"]: p for p in passages}
    raw = _raw_answers()
    for pid in OVERFLOW_IDS:
        p = by_id[pid]
        assert _boundary_duplicates(references[p["video"]], p["reference"], raw[pid]), pid


def test_listening_answers_create_no_duplicate_word_at_boundaries():
    references, passages, answers = _real_inputs()
    problems = {}
    for p in passages:
        heard = answers.get(p["id"], "")
        new = p["texte_ecrit"] if heard == rescore.INAUDIBLE else heard
        assert new, f"{p['id']} : réponse vide"
        dup = _boundary_duplicates(references[p["video"]], p["reference"], new)
        if dup:
            problems[p["id"]] = sorted(dup)
    assert not problems

"""Tests de la logique de rescore.py (S0-1 ter) : règle du « ? », médiane, règle Cloud.

N'utilise que la bibliothèque standard : rescore.py ne charge jiwer qu'au calcul du WER.
"""

from __future__ import annotations

import importlib.util
import sys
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

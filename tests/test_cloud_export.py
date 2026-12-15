"""Export des sous-titres (cloud/export.py) : formats SRT et WebVTT, relus par ffmpeg."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from cloud.export import Replique, srt, webvtt

REPLIQUES = [
    Replique(93.5, 95.0, "Deuxième phrase."),
    Replique(90.42, 93.1, "Bonjour, je m'appelle Ida."),
]


def test_srt() -> None:
    assert srt(REPLIQUES) == (
        "1\n00:01:30,420 --> 00:01:33,100\nBonjour, je m'appelle Ida.\n"
        "\n"
        "2\n00:01:33,500 --> 00:01:35,000\nDeuxième phrase.\n"
    )


def test_webvtt() -> None:
    assert webvtt(REPLIQUES) == (
        "WEBVTT\n"
        "\n"
        "00:01:30.420 --> 00:01:33.100\nBonjour, je m'appelle Ida.\n"
        "\n"
        "00:01:33.500 --> 00:01:35.000\nDeuxième phrase.\n"
    )


def test_vide() -> None:
    assert srt([]) == ""
    assert webvtt([]) == "WEBVTT\n"


def test_heures_et_arrondi_a_la_milliseconde() -> None:
    texte = srt([Replique(3725.0004, 3726.9996, "x")])
    assert "01:02:05,000 --> 01:02:07,000" in texte


def test_texte_nettoye() -> None:
    """Saut de ligne, ligne vide ou flèche dans le texte casseraient la réplique."""
    texte = srt([Replique(0, 1, "  un\n\ndeux --> trois  "), Replique(2, 3, "   ")])
    assert texte == "1\n00:00:00,000 --> 00:00:01,000\nun deux -> trois\n"


def test_webvtt_echappe_les_balises() -> None:
    assert "a &lt;b&gt; &amp; c" in webvtt([Replique(0, 1, "a <b> & c")])


def test_fin_avant_le_debut_corrigee() -> None:
    assert "00:00:05,000 --> 00:00:05,500" in srt([Replique(5, 5, "x")])


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)")
@pytest.mark.parametrize(("fonction", "extension"), [(srt, "srt"), (webvtt, "vtt")])
def test_relu_par_ffmpeg(tmp_path: Path, fonction, extension: str) -> None:
    """ffmpeg (le moteur de nombreux lecteurs) relit le fichier et retrouve les répliques."""
    fichier = tmp_path / f"st.{extension}"
    fichier.write_text(fonction(REPLIQUES + [Replique(1, 2, "a <b> & c")]), encoding="utf-8")
    sortie = subprocess.run(  # noqa: S603 (liste d'arguments, sans shell)
        ["ffmpeg", "-v", "error", "-i", str(fichier), "-f", "srt", "-"],  # noqa: S607
        check=True, capture_output=True, text=True,
    )
    assert sortie.stdout.count("-->") == 3
    assert "Bonjour, je m'appelle Ida." in sortie.stdout

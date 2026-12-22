"""Blocs de l'Edge lancés dans le même processus (décision du 2026-12-11)."""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import pytest

from edge import blocs
from edge.settings import EdgeSettings

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent")


def test_sans_source_aucun_bloc(tmp_path: Path) -> None:
    settings = EdgeSettings(node_id="edge-a", buffer_dir=tmp_path, envoyeur=False,
                            transcripteur=False, audio_opus=False)
    assert blocs.demarrer(settings, threading.Event()) == []


def test_sans_source_le_transcripteur_demarre_seul(tmp_path: Path) -> None:
    settings = EdgeSettings(node_id="edge-a", buffer_dir=tmp_path, envoyeur=False,
                            audio_opus=False)
    arret = threading.Event()
    fils = blocs.demarrer(settings, arret)
    assert [f.name for f in fils] == ["transcripteur"]
    arret.set()
    for fil in fils:
        fil.join(timeout=5)
        assert not fil.is_alive()


def test_envoyeur_demarre_puis_s_arrete(tmp_path: Path) -> None:
    settings = EdgeSettings(node_id="edge-a", buffer_dir=tmp_path,
                            cloud_url="http://127.0.0.1:9", transcripteur=False,
                            audio_opus=False)
    arret = threading.Event()
    fils = blocs.demarrer(settings, arret)
    assert [f.name for f in fils] == ["envoyeur"]
    assert (tmp_path / "a-envoyer").is_dir() and (tmp_path / "envoye").is_dir()
    arret.set()
    for fil in fils:
        fil.join(timeout=5)
        assert not fil.is_alive()


def test_audio_opus_demarre_par_defaut(tmp_path: Path) -> None:
    """#136 : audio Opus actif par défaut ; EDGE_AUDIO_OPUS=false l'arrête (tests ci-dessus)."""
    settings = EdgeSettings(node_id="edge-a", buffer_dir=tmp_path, envoyeur=False,
                            transcripteur=False)
    assert settings.audio_opus
    arret = threading.Event()
    fils = blocs.demarrer(settings, arret)
    assert [f.name for f in fils] == ["audio"]
    arret.set()
    for fil in fils:
        fil.join(timeout=5)
        assert not fil.is_alive()


def test_decoupeur_demarre_puis_s_arrete(tmp_path: Path) -> None:
    settings = EdgeSettings(node_id="edge-b", buffer_dir=tmp_path, source_url="mire",
                            envoyeur=False, transcripteur=False, audio_opus=False)
    arret = threading.Event()
    fils = blocs.demarrer(settings, arret)
    assert [f.name for f in fils] == ["decoupeur"]
    limite = time.monotonic() + 60
    while not list((tmp_path / "a-envoyer").glob("edge-b__*__0__480p.json")):
        assert time.monotonic() < limite, "aucun segment produit"
        time.sleep(0.5)
    arret.set()
    for fil in fils:
        fil.join(timeout=20)
        assert not fil.is_alive()

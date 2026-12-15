"""Cas limites du son (B7, S1-7 ; D1 bis) : script donnees/cas-test/fabriquer_cas_test.sh.

Testé sur une mire de 40 s (image testsrc2, son sinusoïdal continu) : les vraies vidéos C1, C6
et C9 restent hors Git. Silences de 5 s à 10 s et 25 s, pour un test rapide.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "donnees" / "cas-test" / "fabriquer_cas_test.sh"
REGLAGES = {"SILENCES": "10 25", "SILENCE_S": "5", "BRUIT_SNR_DB": "0"}

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent")


def lancer(*cmd: str | Path, env: dict[str, str] | None = None,
           check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 (liste d'arguments, sans shell)
        [str(c) for c in cmd], capture_output=True, text=True, timeout=180, check=check,
        env={**os.environ, **(env or {})})


def fabriquer(sortie: Path, *sources: Path, un_coeur: bool = False) -> str:
    prefixe = ["taskset", "-c", "0"] if un_coeur and shutil.which("taskset") else []
    return lancer(*prefixe, SCRIPT, sortie, *sources, env=REGLAGES).stdout


def durees(fichier: Path) -> dict[str, float]:
    sortie = lancer("ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
                    "-of", "json", fichier).stdout
    return {f["codec_type"]: float(f["duration"]) for f in json.loads(sortie)["streams"]}


def md5_video(fichier: Path) -> str:
    return lancer("ffmpeg", "-v", "error", "-i", fichier, "-map", "0:v", "-c", "copy",
                  "-f", "md5", "-").stdout


def niveau_moyen_db(fichier: Path) -> float:
    sortie = lancer("ffmpeg", "-hide_banner", "-i", fichier, "-af", "volumedetect",
                    "-f", "null", "-").stderr
    return float(re.search(r"mean_volume: (-?[\d.]+) dB", sortie).group(1))


@pytest.fixture(scope="module")
def cas(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, str]:
    """Mire de 40 s tournée de 90° (vidéo de téléphone) ; renvoie (source, sortie, tableau)."""
    dossier = tmp_path_factory.mktemp("cas")
    brute = dossier / "brute.mp4"
    lancer("ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
           "testsrc2=size=640x360:rate=25:duration=40", "-f", "lavfi", "-i",
           "sine=frequency=440:sample_rate=44100:duration=40", "-c:v", "libx264",
           "-preset", "ultrafast", "-c:a", "aac", brute)
    source = dossier / "M1.mp4"
    lancer("ffmpeg", "-v", "error", "-y", "-display_rotation", "90", "-i", brute,
           "-c", "copy", source)
    tableau = fabriquer(dossier / "sortie", source)
    return source, dossier / "sortie", tableau


def test_sans_son(cas: tuple[Path, Path, str]) -> None:
    source, sortie, _ = cas
    fichier = sortie / "M1-sans-son.mp4"
    assert set(durees(fichier)) == {"video"}
    # Vidéo recopiée sans réencodage : mêmes images que la source.
    assert md5_video(fichier) == md5_video(source)


def test_silences_inseres_aux_bons_endroits(cas: tuple[Path, Path, str]) -> None:
    _, sortie, _ = cas
    fichier = sortie / "M1-silences.mp4"
    d = durees(fichier)
    assert d["video"] == pytest.approx(50, abs=0.1)  # 40 s + 2 × 5 s, rien de retiré
    assert d["audio"] == pytest.approx(d["video"], abs=0.1)  # image et son restent alignés
    sortie_ffmpeg = lancer("ffmpeg", "-hide_banner", "-i", fichier, "-af",
                           "silencedetect=n=-50dB:d=1", "-f", "null", "-").stderr
    bornes = [round(float(t), 1) for t in
              re.findall(r"silence_(?:start|end): ([\d.]+)", sortie_ffmpeg)]
    # Morceaux 0-10 s, puis 10-25 s, puis 25-40 s, chacun suivi de 5 s de silence sauf le dernier.
    assert bornes == [10.0, 15.0, 30.0, 35.0]


def test_rotation_appliquee(cas: tuple[Path, Path, str]) -> None:
    _, sortie, _ = cas
    dimensions = lancer("ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                        "stream=width,height", "-of", "csv=p=0",
                        sortie / "M1-silences.mp4").stdout.strip()
    assert dimensions == "360,640"  # vidéo réencodée déjà tournée


def test_bruit_au_niveau_demande(cas: tuple[Path, Path, str]) -> None:
    source, sortie, _ = cas
    fichier = sortie / "M1-bruit.mp4"
    assert durees(fichier)["audio"] == pytest.approx(durees(source)["audio"], abs=0.1)
    # Bruit au même niveau moyen que la source (0 dB d'écart) : puissances additionnées,
    # le niveau monte de 10·log10(2) ≈ 3 dB.
    assert niveau_moyen_db(fichier) - niveau_moyen_db(source) == pytest.approx(3.0, abs=0.3)


def test_tableau_des_empreintes(cas: tuple[Path, Path, str]) -> None:
    source, sortie, tableau = cas
    lignes = dict(re.findall(r"^\|([a-z-]+)\|[^|]+\|([0-9a-f]{64})\|$", tableau, re.M))
    assert set(lignes) == {"source", "sans-son", "silences", "bruit"}
    attendu = lancer("sha256sum", source, sortie / "M1-bruit.mp4").stdout.split()
    assert (lignes["source"], lignes["bruit"]) == (attendu[0], attendu[2])
    assert not list(sortie.glob("*.tmp"))


def test_reproductible_sur_un_seul_coeur(cas: tuple[Path, Path, str], tmp_path: Path) -> None:
    source, _, tableau = cas
    assert fabriquer(tmp_path, source, un_coeur=True).split("|Cas|")[1] == tableau.split("|Cas|")[1]


def test_position_hors_de_la_video_refusee(cas: tuple[Path, Path, str], tmp_path: Path) -> None:
    source, _, _ = cas
    resultat = lancer(SCRIPT, tmp_path, source, env={**REGLAGES, "SILENCES": "10 90"},
                      check=False)
    assert resultat.returncode != 0
    assert "hors de la vidéo" in resultat.stderr


def test_source_sans_son_refusee(cas: tuple[Path, Path, str], tmp_path: Path) -> None:
    _, sortie, _ = cas
    resultat = lancer(SCRIPT, tmp_path, sortie / "M1-sans-son.mp4", env=REGLAGES, check=False)
    assert resultat.returncode != 0

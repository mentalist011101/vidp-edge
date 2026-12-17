"""Listes HLS du Cloud (cloud/hls.py) : règles de F6 et lecture réelle par ffprobe."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cloud.hls import (
    SegmentHls,
    VarianteHls,
    debit_crete,
    liste_maitresse,
    liste_variante,
    suite_continue,
)


def segs(*numeros: int, reprise: int = 0, duree: float = 6.0) -> list[SegmentHls]:
    return [SegmentHls(n, reprise, duree) for n in numeros]


def test_suite_continue_s_arrete_au_premier_trou() -> None:
    suite = suite_continue(segs(0, 1, 2, 4, 5))
    assert [s.numero for s in suite] == [0, 1, 2]


def test_suite_vide_sans_segment_zero() -> None:
    assert suite_continue(segs(1, 2, 3)) == []


def test_suite_independante_de_l_ordre_d_arrivee() -> None:
    assert [s.numero for s in suite_continue(segs(2, 0, 1))] == [0, 1, 2]


def test_liste_en_cours_type_event_sans_fin() -> None:
    texte = liste_variante(segs(0, 1), nominale_s=6)
    assert "#EXT-X-PLAYLIST-TYPE:EVENT" in texte
    assert "#EXT-X-ENDLIST" not in texte
    assert texte.count("#EXTINF:6.000,") == 2
    assert texte.splitlines()[-1] == "seg_000001.ts"


def test_liste_ne_montre_que_la_suite_continue() -> None:
    texte = liste_variante(segs(0, 1, 3), nominale_s=6)
    assert "seg_000001.ts" in texte
    assert "seg_000003.ts" not in texte


def test_extinf_reprend_la_duree_recue() -> None:
    texte = liste_variante([SegmentHls(0, 0, 6.0), SegmentHls(1, 0, 2.48)], nominale_s=6)
    assert "#EXTINF:2.480," in texte


def test_discontinuite_quand_la_reprise_change() -> None:
    texte = liste_variante(segs(0, 1) + segs(2, 3, reprise=1), nominale_s=6)
    lignes = texte.splitlines()
    i = lignes.index("#EXT-X-DISCONTINUITY")
    assert lignes[i - 1] == "seg_000001.ts"
    assert lignes[i + 2] == "seg_000002.ts"
    assert texte.count("#EXT-X-DISCONTINUITY") == 1


def test_fin_ajoutee_seulement_si_la_suite_est_complete() -> None:
    assert "#EXT-X-ENDLIST" in liste_variante(segs(0, 1, 2), nominale_s=6, dernier_segment=2)
    # Fin reçue, mais le segment 1 manque encore : la liste n'est pas close.
    assert "#EXT-X-ENDLIST" not in liste_variante(segs(0, 2), nominale_s=6, dernier_segment=2)


def test_duree_cible_couvre_le_segment_le_plus_long() -> None:
    texte = liste_variante([SegmentHls(0, 0, 6.2)], nominale_s=6)
    assert "#EXT-X-TARGETDURATION:7" in texte


def test_liste_maitresse_du_plus_leger_au_plus_lourd() -> None:
    texte = liste_maitresse([VarianteHls("480p", 1_600_000), VarianteHls("360p", 900_000)])
    assert texte.splitlines()[2:] == [
        "#EXT-X-STREAM-INF:BANDWIDTH=900000",
        "360p/index.m3u8",
        "#EXT-X-STREAM-INF:BANDWIDTH=1600000",
        "480p/index.m3u8",
    ]


def test_debit_crete() -> None:
    segments = [SegmentHls(0, 0, 6.0, 600_000), SegmentHls(1, 0, 2.0, 300_000)]
    assert debit_crete(segments) == 1_200_000
    assert debit_crete([]) is None


def executer(*args: str) -> str:
    """Lance ffmpeg ou ffprobe (liste d'arguments, sans shell) et rend la sortie standard."""
    sortie = subprocess.run(args, check=True, capture_output=True, text=True)  # noqa: S603
    return sortie.stdout


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)")
def test_liste_lisible_par_ffprobe_avec_une_reprise(tmp_path: Path) -> None:
    """Deux lancements de ffmpeg (deux reprises), comme après une coupure de la caméra."""
    for premier in (0, 2):
        executer(
            "ffmpeg", "-v", "error", "-f", "lavfi", "-t", "2", "-i", "testsrc2=size=160x90:rate=10",
            "-f", "lavfi", "-t", "2", "-i", "sine", "-c:v", "libx264", "-g", "10", "-c:a", "aac",
            "-f", "hls", "-hls_time", "1", "-hls_list_size", "0", "-start_number", str(premier),
            "-hls_segment_filename", str(tmp_path / "seg_%06d.ts"),
            str(tmp_path / f"ffmpeg_{premier}.m3u8"),
        )
    segments = segs(0, 1, duree=1.0) + segs(2, 3, reprise=1, duree=1.0)
    (tmp_path / "index.m3u8").write_text(liste_variante(segments, nominale_s=1, dernier_segment=3))
    infos = json.loads(executer(
        "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
        "-of", "json", str(tmp_path / "index.m3u8"),
    ))
    assert {s["codec_type"] for s in infos["streams"]} == {"video", "audio"}
    assert float(infos["format"]["duration"]) == pytest.approx(4.0, abs=0.3)

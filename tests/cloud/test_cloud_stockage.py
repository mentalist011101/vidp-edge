"""Couche de stockage du Cloud (cloud/stockage.py) : arborescence de F6, chemins sûrs."""

from __future__ import annotations

from pathlib import Path

import pytest

from cloud.stockage import DepotTravail, Stockage


def test_arborescence_du_contrat(tmp_path: Path) -> None:
    stockage = Stockage(tmp_path)
    chemin = stockage.ecrire_segment("edge-a", "cam1-20261214-090000", "480p", 17, b"ts")
    assert chemin == tmp_path / "edge-a/cam1-20261214-090000/480p/seg_000017.ts"
    assert chemin.read_bytes() == b"ts"
    stockage.ecrire_liste_variante("edge-a", "cam1-20261214-090000", "480p", "#EXTM3U\n")
    stockage.ecrire_liste_maitresse("edge-a", "cam1-20261214-090000", "#EXTM3U\n")
    dossier = tmp_path / "edge-a/cam1-20261214-090000"
    assert (dossier / "480p/index.m3u8").read_text() == "#EXTM3U\n"
    assert (dossier / "maitre.m3u8").exists()
    assert not list(tmp_path.rglob("*.tmp"))


def test_reecriture_remplace_le_contenu(tmp_path: Path) -> None:
    stockage = Stockage(tmp_path)
    stockage.ecrire_liste_maitresse("edge-a", "v", "a")
    stockage.ecrire_liste_maitresse("edge-a", "v", "b")
    assert (tmp_path / "edge-a/v/maitre.m3u8").read_text() == "b"


@pytest.mark.parametrize(
    ("node", "video", "variante", "numero"),
    [
        ("..", "v", "360p", 0),
        ("edge-a", "../x", "360p", 0),
        ("edge-a", "v/w", "360p", 0),
        ("Edge-A", "v", "360p", 0),
        ("edge-a", "v", "1080p", 0),
        ("edge-a", "v", "360p", -1),
    ],
)
def test_identifiants_refuses(tmp_path: Path, node: str, video: str, variante: str,
                              numero: int) -> None:
    with pytest.raises(ValueError):
        Stockage(tmp_path).chemin_segment(node, video, variante, numero)


def test_url_publique() -> None:
    assert Stockage.url_maitresse("edge-a", "v") == "/media/edge-a/v/maitre.m3u8"


def test_depot_travail_noms_du_buffer_et_chemin_relatif(tmp_path: Path) -> None:
    depot = DepotTravail(tmp_path)
    relatif = depot.ecrire("edge-a", "v", "opus", 3, b"ogg")
    assert relatif == Path("edge-a/v/opus/blk_000003.opus")
    assert (tmp_path / relatif).read_bytes() == b"ogg"
    assert depot.relatif("edge-a", "v", "original", 17) == Path("edge-a/v/original/orig_000017.ts")
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize(("node", "variante", "numero"), [
    ("../x", "opus", 0), ("edge-a", "360p", 0), ("edge-a", "opus", -1),
])
def test_depot_travail_refuse(tmp_path: Path, node: str, variante: str, numero: int) -> None:
    with pytest.raises(ValueError):
        DepotTravail(tmp_path).relatif(node, "v", variante, numero)


"""Bascule 360p/480p (S0-3 option A, S3-3) : le 360p remplace un 480p en retard dans la liste
480p, une entrée publiée ne change plus, et `complet.m3u8` propose le 480p complet ensuite."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.hls import (
    Entree,
    SegmentHls,
    VarianteHls,
    entrees_avec_repli,
    liste_complete_vod,
    liste_maitresse,
    texte_liste,
)
from cloud.settings import CloudSettings
from tests.cloud.test_cloud_reception import NODE, VIDEO, put_segment, put_video


def segs(*numeros: int, reprise: int = 0, duree: float = 6.0) -> list[SegmentHls]:
    return [SegmentHls(n, reprise, duree) for n in numeros]


def sources(entrees: list[Entree]) -> list[str]:
    return [("360p" if e.repli else "480p") + f":{e.segment.numero}" for e in entrees]


# --- Règle de substitution (fonctions pures) ----------------------------------------------


def test_un_segment_de_retard_est_normal_pas_de_substitution() -> None:
    entrees, nouveaux = entrees_avec_repli(segs(0), segs(0, 1), deja_substitues=set(), avance=2)
    assert sources(entrees) == ["480p:0"]
    assert nouveaux == []


def test_substitution_quand_le_360p_a_assez_d_avance() -> None:
    # 480p : 0 ; 360p : 0 à 3. Le 1 a deux 360p après lui (2, 3) : substitué. Le 2 n'en a
    # qu'un : son 480p peut encore arriver, la liste s'arrête.
    entrees, nouveaux = entrees_avec_repli(segs(0), segs(0, 1, 2, 3), deja_substitues=set(),
                                           avance=2)
    assert sources(entrees) == ["480p:0", "360p:1"]
    assert nouveaux == [1]


def test_entree_publiee_en_360p_le_reste_apres_l_arrivee_du_480p() -> None:
    entrees, nouveaux = entrees_avec_repli(segs(0, 1, 2), segs(0, 1, 2), deja_substitues={1},
                                           avance=2)
    assert sources(entrees) == ["480p:0", "360p:1", "480p:2"]
    assert nouveaux == []


def test_avance_zero_desactive_la_substitution() -> None:
    entrees, nouveaux = entrees_avec_repli(segs(0), segs(*range(10)), deja_substitues=set(),
                                           avance=0)
    assert sources(entrees) == ["480p:0"]
    assert nouveaux == []


def test_substitution_limitee_a_la_suite_continue_du_360p() -> None:
    # Le 360p 2 manque : la suite continue du 360p s'arrête au 1, rien n'a assez d'avance.
    entrees, _ = entrees_avec_repli(segs(0), segs(0, 1, 3, 4, 5), deja_substitues=set(), avance=2)
    assert sources(entrees) == ["480p:0"]


def test_texte_discontinuites_autour_du_360p_et_chemin_relatif() -> None:
    entrees = [Entree(SegmentHls(0, 0, 6.0)), Entree(SegmentHls(1, 0, 6.0), repli=True),
               Entree(SegmentHls(2, 0, 6.0))]
    texte = texte_liste(entrees, nominale_s=6, dernier_segment=None)
    lignes = texte.splitlines()
    assert "#EXT-X-PLAYLIST-TYPE:EVENT" in lignes
    i = lignes.index("../360p/seg_000001.ts")
    assert lignes[i - 2] == "#EXT-X-DISCONTINUITY"  # avant : #EXTINF puis le segment
    assert lignes[i + 1] == "#EXT-X-DISCONTINUITY"
    assert lignes.count("#EXT-X-DISCONTINUITY") == 2
    assert "#EXT-X-ENDLIST" not in lignes


def test_liste_complete_vod_seulement_quand_tout_est_arrive() -> None:
    assert liste_complete_vod(segs(0, 1), nominale_s=6, dernier_segment=None) is None
    assert liste_complete_vod(segs(0, 2), nominale_s=6, dernier_segment=2) is None
    texte = liste_complete_vod(segs(0, 1, 2), nominale_s=6, dernier_segment=2)
    assert texte is not None
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in texte
    assert "../360p" not in texte
    assert texte.rstrip().endswith("#EXT-X-ENDLIST")


def test_liste_maitresse_pointe_vers_la_liste_donnee() -> None:
    texte = liste_maitresse([VarianteHls("360p", 800_000),
                             VarianteHls("480p", 1_500_000, "complet.m3u8")])
    assert "360p/index.m3u8" in texte
    assert "480p/complet.m3u8" in texte


# --- Lecture réelle par ffmpeg ------------------------------------------------------------


def executer(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout  # noqa: S603


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)")
def test_liste_480p_avec_360p_substitue_decodee_par_ffmpeg(tmp_path: Path) -> None:
    """Vrais segments 360p et 480p de la mire ; la liste 480p emprunte le 360p au segment 1.
    ffmpeg suit le chemin `../360p/`, passe les discontinuités et décode les 3 segments."""
    for variante, taille in (("360p", "160x90"), ("480p", "320x180")):
        dossier = tmp_path / variante
        dossier.mkdir()
        executer(
            "ffmpeg", "-v", "error", "-f", "lavfi", "-t", "3",
            "-i", f"testsrc2=size={taille}:rate=10", "-c:v", "libx264", "-g", "10",
            "-f", "hls", "-hls_time", "1", "-hls_list_size", "0",
            "-hls_segment_filename", str(dossier / "seg_%06d.ts"), str(dossier / "ffmpeg.m3u8"),
        )
    entrees = [Entree(SegmentHls(0, 0, 1.0)), Entree(SegmentHls(1, 0, 1.0), repli=True),
               Entree(SegmentHls(2, 0, 1.0))]
    liste = tmp_path / "480p" / "index.m3u8"
    liste.write_text(texte_liste(entrees, nominale_s=1, dernier_segment=2))

    trames = executer(
        "ffprobe", "-v", "error", "-count_frames", "-select_streams", "v",
        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(liste),
    )
    assert int(trames.split()[0]) == pytest.approx(30, abs=2)  # 3 s à 10 images/s


# --- Par l'API de réception (PostgreSQL) --------------------------------------------------


def lire(media: Path, chemin: str) -> str:
    return (media / NODE / VIDEO / chemin).read_text()


def envoyer(client: TestClient, variante: str, *numeros: int) -> None:
    for n in numeros:
        reponse = put_segment(client, n, f"{variante}-{n}".encode(), variante=variante,
                              debut_s=6.0 * n)
        assert reponse.status_code == 201, reponse.text


def substitutions(base: str) -> int:
    with psycopg.connect(base) as conn:
        return conn.execute("SELECT count(*) FROM substitutions").fetchone()[0]


def test_ordre_normal_aucune_substitution(client: TestClient, media: Path, base: str) -> None:
    put_video(client)
    for n in range(4):  # ordre du contrat : 360p puis 480p de chaque segment
        envoyer(client, "360p", n)
        envoyer(client, "480p", n)
    assert "../360p" not in lire(media, "480p/index.m3u8")
    assert "seg_000003.ts" in lire(media, "480p/index.m3u8")
    assert substitutions(base) == 0


def test_480p_en_retard_remplace_puis_fige(client: TestClient, media: Path, base: str) -> None:
    put_video(client)
    envoyer(client, "360p", 0)
    envoyer(client, "480p", 0)
    envoyer(client, "360p", 1, 2, 3)  # palier 1 : le 480p est suspendu (F4)
    texte = lire(media, "480p/index.m3u8")
    assert "../360p/seg_000001.ts" in texte
    assert "seg_000002.ts" not in texte  # le 360p n'a qu'un segment d'avance sur le 2
    assert substitutions(base) == 1

    envoyer(client, "480p", 1, 2)  # le 480p revient
    apres = lire(media, "480p/index.m3u8")
    assert apres.startswith(texte)  # liste EVENT : on ajoute des lignes, rien d'autre
    assert "../360p/seg_000001.ts" in apres  # l'entrée publiée ne change pas
    assert "\nseg_000002.ts" in apres
    assert substitutions(base) == 1
    assert "480p/index.m3u8" in lire(media, "maitre.m3u8")


def test_fin_et_tout_le_480p_recu_liste_complete(client: TestClient, media: Path) -> None:
    put_video(client)
    envoyer(client, "360p", 0)
    envoyer(client, "480p", 0)
    envoyer(client, "360p", 1, 2, 3)
    fin = {"dernier_segment": 3, "fin": "2026-12-14T09:05:00.000Z"}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin", json=fin).status_code == 201
    assert not (media / NODE / VIDEO / "480p" / "complet.m3u8").exists()

    envoyer(client, "480p", 1, 2, 3)
    complet = lire(media, "480p/complet.m3u8")
    assert "#EXT-X-PLAYLIST-TYPE:VOD" in complet
    assert "../360p" not in complet
    assert complet.rstrip().endswith("#EXT-X-ENDLIST")
    assert "480p/complet.m3u8" in lire(media, "maitre.m3u8")
    index = lire(media, "480p/index.m3u8")  # ceux qui lisent déjà gardent leur liste
    assert "../360p/seg_000001.ts" in index
    assert index.rstrip().endswith("#EXT-X-ENDLIST")


@pytest.fixture
def client_sans_substitution(base: str, media: Path, travail: Path) -> Iterator[TestClient]:
    settings = CloudSettings(database_url=base, media_dir=media, travail_dir=travail,
                             max_segment_octets=100_000, hls_avance_substitution=0)
    with TestClient(create_app(settings)) as c:
        yield c


def test_reglage_zero_desactive(client_sans_substitution: TestClient, media: Path) -> None:
    put_video(client_sans_substitution)
    envoyer(client_sans_substitution, "360p", 0, 1, 2, 3)
    texte = lire(media, "480p/index.m3u8")
    assert texte.startswith("#EXTM3U")
    assert "seg_" not in texte  # le 480p 0 manque : la liste reste vide

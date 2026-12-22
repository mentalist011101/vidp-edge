"""Réception du Cloud (cloud/reception.py) : cas obligatoires du contrat (INTERFACES.md, 7).

- même PUT deux fois → 201 puis 200, et une seule ligne ;
- même clé, autre empreinte → 409 ;
- segment avant la vidéo → 404 ;
- liste HLS lisible par ffprobe.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from common.contrat import SousTitres, VideoMeta

EXEMPLES = Path(__file__).parents[2] / "common" / "exemples"
NODE, VIDEO = "edge-a", "cam1-20261214-090000"


def video_json(**changements: object) -> dict:
    meta = json.loads((EXEMPLES / "video.json").read_text())
    return VideoMeta.model_validate({**meta, **changements}).model_dump(by_alias=True)


def st_json(**changements: object) -> dict:
    st = json.loads((EXEMPLES / "sous-titres.json").read_text())
    return SousTitres.model_validate({**st, **changements}).model_dump(by_alias=True)


def entetes(corps: bytes, *, reprise: int = 0, debut_s: float = 0.0, duree_s: float = 6.0,
            sha: str | None = None) -> dict[str, str]:
    return {
        "Content-Type": "video/mp2t",
        "X-VidP-Sha256": sha or hashlib.sha256(corps).hexdigest(),
        "X-VidP-Duree-S": str(duree_s),
        "X-VidP-Debut-S": str(debut_s),
        "X-VidP-Reprise": str(reprise),
        "X-VidP-Produit": "2026-12-14T09:01:48.412Z",
    }


def put_video(client: TestClient, **changements: object):
    return client.put(f"/api/v1/videos/{NODE}/{VIDEO}", json=video_json(**changements))


def put_segment(client: TestClient, numero: int, corps: bytes, variante: str = "360p", **kw):
    return client.put(f"/api/v1/segments/{NODE}/{VIDEO}/{variante}/{numero}",
                      content=corps, headers=entetes(corps, **kw))


def compter(base: str, table: str) -> int:
    with psycopg.connect(base) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def liste(media: Path, variante: str) -> str:
    return (media / NODE / VIDEO / variante / "index.m3u8").read_text()


# --- Vidéo -------------------------------------------------------------------------------


def test_video_deux_fois_201_puis_200_une_seule_ligne(client: TestClient, base: str) -> None:
    premier = put_video(client)
    assert premier.status_code == 201
    assert premier.json() == {"cle": f"{NODE}/{VIDEO}/-/-", "statut": "cree"}
    second = put_video(client)
    assert second.status_code == 200
    assert second.json()["statut"] == "deja_recu"
    assert compter(base, "videos") == 1


def test_video_meme_cle_autre_contenu_409(client: TestClient) -> None:
    put_video(client)
    reponse = put_video(client, titre="Autre titre")
    assert reponse.status_code == 409
    assert reponse.json()["erreur"] == "conflit"


def test_video_cree_des_listes_vides(client: TestClient, media: Path) -> None:
    put_video(client)
    assert "#EXT-X-PLAYLIST-TYPE:EVENT" in liste(media, "360p")
    assert "360p/index.m3u8" in (media / NODE / VIDEO / "maitre.m3u8").read_text()
    assert client.get(f"/media/{NODE}/{VIDEO}/maitre.m3u8").status_code == 200


def test_video_corps_incoherent_avec_l_adresse_422(client: TestClient) -> None:
    reponse = client.put(f"/api/v1/videos/{NODE}/autre-video", json=video_json())
    assert reponse.status_code == 422
    assert reponse.json()["erreur"] == "cle_incoherente"


def test_video_invalide_422_au_format_du_contrat(client: TestClient) -> None:
    reponse = client.put(f"/api/v1/videos/{NODE}/{VIDEO}", json={"schema": 1})
    assert reponse.status_code == 422
    assert reponse.json()["erreur"] == "invalide"


# --- Segments ----------------------------------------------------------------------------


def test_segment_avant_la_video_404(client: TestClient, base: str) -> None:
    reponse = put_segment(client, 0, b"ts")
    assert reponse.status_code == 404
    assert reponse.json()["erreur"] == "video_inconnue"
    assert compter(base, "segments") == 0


def test_segment_deux_fois_201_puis_200_une_seule_ligne(client: TestClient, base: str,
                                                         media: Path) -> None:
    put_video(client)
    premier = put_segment(client, 0, b"segment-0")
    assert premier.status_code == 201
    assert premier.json() == {"cle": f"{NODE}/{VIDEO}/0/360p", "statut": "cree"}
    second = put_segment(client, 0, b"segment-0")
    assert second.status_code == 200
    assert second.json()["statut"] == "deja_recu"
    assert compter(base, "segments") == 1
    assert (media / NODE / VIDEO / "360p/seg_000000.ts").read_bytes() == b"segment-0"


def test_segment_meme_cle_autre_empreinte_409_fichier_intact(client: TestClient,
                                                             media: Path) -> None:
    put_video(client)
    put_segment(client, 0, b"original")
    reponse = put_segment(client, 0, b"autre contenu")
    assert reponse.status_code == 409
    assert (media / NODE / VIDEO / "360p/seg_000000.ts").read_bytes() == b"original"


def test_segment_empreinte_fausse_422(client: TestClient) -> None:
    put_video(client)
    reponse = put_segment(client, 0, b"ts", sha="0" * 64)
    assert reponse.status_code == 422
    assert reponse.json()["erreur"] == "empreinte_incorrecte"


def test_segment_entete_manquant_422(client: TestClient) -> None:
    put_video(client)
    reponse = client.put(f"/api/v1/segments/{NODE}/{VIDEO}/360p/0", content=b"ts")
    assert reponse.status_code == 422
    assert reponse.json()["erreur"] == "invalide"


def test_segment_trop_gros_422(client: TestClient) -> None:
    """422 (pas 413) : l'envoyeur ne réessaie pas un 422, un segment trop gros le restera."""
    put_video(client)
    reponse = put_segment(client, 0, b"x" * 100_001)
    assert reponse.status_code == 422
    assert reponse.json()["erreur"] == "trop_gros"


def test_segment_variante_non_declaree_422(client: TestClient) -> None:
    put_video(client, variantes=["360p"])
    reponse = put_segment(client, 0, b"ts", variante="480p")
    assert reponse.status_code == 422
    assert reponse.json()["erreur"] == "variante_non_declaree"


def test_liste_suite_continue_et_discontinuite(client: TestClient, media: Path) -> None:
    put_video(client)
    put_segment(client, 0, b"a", debut_s=0.0)
    put_segment(client, 2, b"c", reprise=1, debut_s=20.0, duree_s=4.5)
    assert "seg_000002.ts" not in liste(media, "360p")  # le 1 manque : la liste s'arrête au 0
    put_segment(client, 1, b"b", debut_s=6.0)
    texte = liste(media, "360p")
    assert texte.index("seg_000001.ts") < texte.index("#EXT-X-DISCONTINUITY")
    assert texte.index("#EXT-X-DISCONTINUITY") < texte.index("seg_000002.ts")
    assert "#EXTINF:4.500," in texte


# --- Fin ---------------------------------------------------------------------------------


def test_fin_ferme_la_liste_quand_la_suite_est_complete(client: TestClient,
                                                         media: Path) -> None:
    put_video(client)
    put_segment(client, 0, b"a")
    fin = {"dernier_segment": 1, "fin": "2026-12-14T09:05:00.000Z"}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin", json=fin).status_code == 201
    assert "#EXT-X-ENDLIST" not in liste(media, "360p")
    put_segment(client, 1, b"b")
    assert liste(media, "360p").rstrip().endswith("#EXT-X-ENDLIST")
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin", json=fin).status_code == 200


def test_fin_differente_409(client: TestClient) -> None:
    put_video(client)
    url = f"/api/v1/videos/{NODE}/{VIDEO}/fin"
    client.put(url, json={"dernier_segment": 1, "fin": "2026-12-14T09:05:00.000Z"})
    reponse = client.put(url, json={"dernier_segment": 2, "fin": "2026-12-14T09:05:00.000Z"})
    assert reponse.status_code == 409


def test_fin_avant_la_video_404(client: TestClient) -> None:
    fin = {"dernier_segment": 1, "fin": "2026-12-14T09:05:00.000Z"}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin", json=fin).status_code == 404


# --- Sous-titres -------------------------------------------------------------------------


def test_sous_titres_deux_fois_201_puis_200_une_seule_ligne(client: TestClient,
                                                             base: str) -> None:
    put_video(client)
    url = f"/api/v1/sous-titres/{NODE}/{VIDEO}/3"
    premier = client.put(url, json=st_json())
    assert premier.status_code == 201
    assert premier.json() == {"cle": f"{NODE}/{VIDEO}/3/st", "statut": "cree"}
    assert client.put(url, json=st_json()).status_code == 200
    assert compter(base, "sous_titres") == 1


def test_sous_titres_meme_cle_autre_contenu_409(client: TestClient) -> None:
    put_video(client)
    url = f"/api/v1/sous-titres/{NODE}/{VIDEO}/3"
    client.put(url, json=st_json())
    assert client.put(url, json=st_json(calcul_s=12.0)).status_code == 409


def test_sous_titres_avant_la_video_404(client: TestClient) -> None:
    reponse = client.put(f"/api/v1/sous-titres/{NODE}/{VIDEO}/3", json=st_json())
    assert reponse.status_code == 404


def test_sous_titres_bloc_incoherent_422(client: TestClient) -> None:
    put_video(client)
    reponse = client.put(f"/api/v1/sous-titres/{NODE}/{VIDEO}/4", json=st_json())
    assert reponse.status_code == 422


def test_sous_titres_sans_voix(client: TestClient) -> None:
    put_video(client)
    corps = st_json(voix=False, langue=None, proba_langue=None, segments=[])
    assert client.put(f"/api/v1/sous-titres/{NODE}/{VIDEO}/3", json=corps).status_code == 201


def test_sans_base_configuree_503(media: Path) -> None:
    from cloud.app import create_app
    from cloud.settings import CloudSettings

    with TestClient(create_app(CloudSettings(database_url=None, media_dir=media))) as client:
        reponse = put_video(client)
    assert reponse.status_code == 503
    assert reponse.json()["erreur"] == "base_indisponible"


# --- Lecture réelle par ffprobe ----------------------------------------------------------


def executer(*args: str) -> str:
    sortie = subprocess.run(args, check=True, capture_output=True, text=True)  # noqa: S603
    return sortie.stdout


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)")
def test_liste_hls_lisible_par_ffprobe(client: TestClient, media: Path,
                                       tmp_path: Path) -> None:
    """Vrais segments de la mire, deux reprises, envoyés par l'API ; ffprobe lit le tout."""
    sources = tmp_path / "edge"
    sources.mkdir()
    for premier in (0, 2):  # deux lancements de ffmpeg : reprise 0 (segments 0-1), 1 (2-3)
        executer(
            "ffmpeg", "-v", "error", "-f", "lavfi", "-t", "2", "-i", "testsrc2=size=160x90:rate=10",
            "-f", "lavfi", "-t", "2", "-i", "sine", "-c:v", "libx264", "-g", "10", "-c:a", "aac",
            "-f", "hls", "-hls_time", "1", "-hls_list_size", "0", "-start_number", str(premier),
            "-hls_segment_filename", str(sources / "seg_%06d.ts"),
            str(sources / f"ffmpeg_{premier}.m3u8"),
        )
    put_video(client, segment_s=1)
    for numero in range(4):
        corps = (sources / f"seg_{numero:06d}.ts").read_bytes()
        for variante in ("360p", "480p"):
            reponse = put_segment(client, numero, corps, variante=variante,
                                  reprise=numero // 2, debut_s=float(numero), duree_s=1.0)
            assert reponse.status_code == 201
    fin = {"dernier_segment": 3, "fin": "2026-12-14T09:05:00.000Z"}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin", json=fin).status_code == 201

    for chemin in ("360p/index.m3u8", "maitre.m3u8"):
        infos = json.loads(executer(
            "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
            "-of", "json", str(media / NODE / VIDEO / chemin),
        ))
        assert {"video", "audio"} <= {s["codec_type"] for s in infos["streams"]}
        assert float(infos["format"]["duration"]) == pytest.approx(4.0, abs=0.3)


# --- Concurrence -------------------------------------------------------------------------


def test_envois_simultanes_meme_cle(client: TestClient, base: str, media: Path,
                                    travail: Path) -> None:
    """Huit envois simultanés de la même clé, avec deux contenus : un seul est enregistré,
    le fichier sur disque est le sien, les autres reçoivent 200 (même contenu) ou 409."""
    from concurrent.futures import ThreadPoolExecutor

    from cloud.db import ouvrir_reserve
    from cloud.reception import Contexte, EntetesSegment, ErreurApi, recevoir_segment
    from cloud.stockage import DepotTravail, Stockage

    put_video(client)
    reserve = ouvrir_reserve(base, 8)
    ctx = Contexte(reserve, Stockage(media), 100_000, DepotTravail(travail))
    contenus = [b"contenu-A", b"contenu-B"] * 4

    def envoyer(corps: bytes) -> tuple[bytes, int]:
        sha = hashlib.sha256(corps).hexdigest()
        try:
            reponse = recevoir_segment(ctx, NODE, VIDEO, "360p", 0, corps,
                                       EntetesSegment(sha, 6.0, 0.0, 0, "2026-12-14T09:01:48.412Z"))
            return corps, reponse.status_code
        except ErreurApi as exc:
            return corps, exc.statut

    try:
        with ThreadPoolExecutor(8) as pool:
            resultats = list(pool.map(envoyer, contenus))
    finally:
        reserve.close()
    [(gagnant, _)] = [r for r in resultats if r[1] == 201]
    for corps, statut in resultats:
        if corps != gagnant:
            assert statut == 409
        elif statut != 201:
            assert statut == 200
    assert compter(base, "segments") == 1
    assert (media / NODE / VIDEO / "360p/seg_000000.ts").read_bytes() == gagnant


# --- Blocs audio et morceaux de l'original (contrat F4 du 2026-12-22) ---------------------


def put_audio(client: TestClient, bloc: int, corps: bytes, **kw):
    entetes_audio = entetes(corps, **kw) | {"Content-Type": "audio/ogg"}
    return client.put(f"/api/v1/audio/{NODE}/{VIDEO}/{bloc}", content=corps,
                      headers=entetes_audio)


def travaux(base: str) -> list[tuple]:
    with psycopg.connect(base) as conn:
        return conn.execute("SELECT type, cle, donnees FROM travaux ORDER BY id").fetchall()


def test_audio_stocke_hors_media_et_retranscription_en_file(
    client: TestClient, base: str, media: Path, travail: Path
) -> None:
    put_video(client)
    r = put_audio(client, 3, b"opus-3", debut_s=90.0, duree_s=30.0)
    assert r.status_code == 201
    assert r.json() == {"cle": f"{NODE}/{VIDEO}/3/opus", "statut": "cree"}
    chemin = f"{NODE}/{VIDEO}/opus/blk_000003.opus"
    assert (travail / chemin).read_bytes() == b"opus-3"
    assert not list(media.rglob("*.opus"))  # jamais servi
    [(type_, cle, donnees)] = travaux(base)
    assert (type_, cle) == ("retranscription", f"{NODE}/{VIDEO}/3/opus")
    assert donnees == {"node": NODE, "video": VIDEO, "bloc": 3, "reprise": 0,
                       "debut_s": 90.0, "duree_s": 30.0, "chemin": chemin}
    assert compter(base, "recus") == 1
    assert compter(base, "segments") == 0


def test_audio_rejoue_200_un_seul_travail(client: TestClient, base: str) -> None:
    put_video(client)
    assert put_audio(client, 3, b"opus-3").status_code == 201
    second = put_audio(client, 3, b"opus-3")
    assert second.status_code == 200
    assert second.json()["statut"] == "deja_recu"
    assert len(travaux(base)) == 1


def test_audio_autre_contenu_409(client: TestClient, travail: Path) -> None:
    put_video(client)
    put_audio(client, 3, b"opus-3")
    r = put_audio(client, 3, b"autre")
    assert r.status_code == 409
    assert (travail / NODE / VIDEO / "opus/blk_000003.opus").read_bytes() == b"opus-3"


def test_audio_avant_la_video_404(client: TestClient, base: str) -> None:
    r = put_audio(client, 3, b"opus-3")
    assert r.status_code == 404
    assert r.json()["erreur"] == "video_inconnue"
    assert travaux(base) == []


def test_audio_empreinte_incorrecte_422(client: TestClient, base: str) -> None:
    put_video(client)
    r = put_audio(client, 3, b"opus-3", sha="0" * 64)
    assert r.status_code == 422
    assert travaux(base) == []


def test_original_refuse_en_traitement_edge(client: TestClient, base: str,
                                           travail: Path) -> None:
    put_video(client)
    r = put_segment(client, 17, b"brut", variante="original")
    assert r.status_code == 422
    assert r.json()["erreur"] == "traitement_edge"
    assert not travail.exists() or not list(travail.rglob("*.ts"))
    assert travaux(base) == []


def test_original_en_traitement_cloud_hors_hls_et_en_file(
    client: TestClient, base: str, media: Path, travail: Path
) -> None:
    assert put_video(client, traitement="cloud").status_code == 201
    r = put_segment(client, 17, b"brut-17", variante="original", debut_s=102.0, duree_s=6.0)
    assert r.status_code == 201
    assert r.json() == {"cle": f"{NODE}/{VIDEO}/17/original", "statut": "cree"}
    chemin = f"{NODE}/{VIDEO}/original/orig_000017.ts"
    assert (travail / chemin).read_bytes() == b"brut-17"
    assert not (media / NODE / VIDEO / "original").exists()
    assert "#EXTINF" not in liste(media, "360p")
    [(type_, cle, donnees)] = travaux(base)
    assert (type_, cle) == ("cloud-only", f"{NODE}/{VIDEO}/17/original")
    assert donnees == {"node": NODE, "video": VIDEO, "numero": 17, "reprise": 0,
                       "debut_s": 102.0, "duree_s": 6.0, "chemin": chemin}
    assert put_segment(client, 17, b"brut-17", variante="original").status_code == 200
    assert len(travaux(base)) == 1


def test_traitement_enregistre(client: TestClient, base: str) -> None:
    put_video(client, traitement="cloud")
    with psycopg.connect(base) as conn:
        assert conn.execute("SELECT traitement FROM videos").fetchone()[0] == "cloud"



@pytest.mark.parametrize(("traitement", "attendus"), [
    ("edge", []),
    ("cloud", [("cloud-only", f"{NODE}/{VIDEO}/-/-")]),
])
def test_fin_met_en_file_les_derniers_blocs_en_cloud_only(
    client: TestClient, base: str, traitement: str, attendus: list
) -> None:
    put_video(client, traitement=traitement)
    fin = {"dernier_segment": 3, "fin": "2026-12-14T09:00:24.000Z"}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin", json=fin).status_code == 201
    assert [(t, c) for t, c, _ in travaux(base)] == attendus

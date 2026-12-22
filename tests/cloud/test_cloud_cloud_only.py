"""Mode Cloud-only (cloud/cloud_only.py) : blocs découpés comme sur l'Edge, chaîne complète."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import subprocess
import wave
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from cloud.app import create_app
from cloud.cloud_only import TYPE, CloudOnly, Recu, planifier_blocs, prefixe_contigu
from cloud.db import ouvrir_reserve
from cloud.retranscription import TYPE as TYPE_RETRANSCRIPTION
from cloud.retranscription import Resultat, Retranscription
from cloud.settings import CloudSettings
from cloud.stockage import DepotTravail, Stockage
from cloud.worker import TRAITEMENTS, Worker

EXEMPLES = Path(__file__).resolve().parents[2] / "common" / "exemples"
NODE, VIDEO = "edge-a", "cam1-20261214-090000"


def morceaux(n: int, *, debut: float = 0.0, duree: float = 6.0, premier: int = 0,
             reprise: int = 0) -> list[Recu]:
    return [Recu(premier + i, reprise, debut + i * duree, duree) for i in range(n)]


def resume(plans) -> list[tuple]:
    return [(p.bloc, p.reprise, p.debut_s, p.duree_s, [r.numero for r in p.morceaux])
            for p in plans]


# --- Découpage des blocs (fonction pure) -----------------------------------------------------


def test_blocs_complets_de_30_s() -> None:
    assert resume(planifier_blocs(morceaux(10), 30, fini=False)) == [
        (0, 0, 0.0, 30.0, [0, 1, 2, 3, 4]),
        (1, 0, 30.0, 30.0, [5, 6, 7, 8, 9]),
    ]


def test_dernier_bloc_court_seulement_a_la_fin() -> None:
    recus = morceaux(7)  # 42 s
    assert resume(planifier_blocs(recus, 30, fini=False)) == [(0, 0, 0.0, 30.0, [0, 1, 2, 3, 4])]
    assert resume(planifier_blocs(recus, 30, fini=True))[1] == (1, 0, 30.0, 12.0, [5, 6])


def test_morceau_manquant_bloque_les_blocs_suivants() -> None:
    recus = [r for r in morceaux(10) if r.numero != 2]
    assert [r.numero for r in prefixe_contigu(recus)] == [0, 1]
    assert planifier_blocs(recus, 30, fini=True) == []


def test_reprise_blocs_alignes_et_numerotation_continue() -> None:
    # Comme sur l'Edge : la reprise 1 commence à son décalage (temps de la coupure exclu),
    # le dernier bloc de la reprise 0 est plus court, les numéros se suivent.
    recus = morceaux(6) + morceaux(5, debut=702.317, premier=6, reprise=1)
    assert resume(planifier_blocs(recus, 30, fini=False)) == [
        (0, 0, 0.0, 30.0, [0, 1, 2, 3, 4]),
        (1, 0, 30.0, 6.0, [5]),
        (2, 1, 702.317, 30.0, [6, 7, 8, 9, 10]),
    ]


def test_morceaux_de_durees_inegales() -> None:
    # En direct, les morceaux suivent les images clés de la caméra (environ 6 s).
    recus = [Recu(0, 0, 0.0, 8.0), Recu(1, 0, 8.0, 4.0), Recu(2, 0, 12.0, 20.0)]
    assert resume(planifier_blocs(recus, 30, fini=False)) == [(0, 0, 0.0, 30.0, [0, 1, 2])]


def test_fin_ignoree_si_un_morceau_manque() -> None:
    recus = [r for r in morceaux(7) if r.numero != 6] + [Recu(7, 0, 42.0, 6.0)]
    assert len(planifier_blocs(recus, 30, fini=True)) == 1


def test_type_connu_du_worker() -> None:
    assert TYPE in TRAITEMENTS


# --- Chaîne complète : PUT des morceaux → worker → segments, blocs, finale -------------------

pytestmark_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent")


class FauxMoteur:
    nom = "faux-turbo"

    def __init__(self) -> None:
        self.appels: list[Path] = []

    def transcrire(self, audio: Path) -> Resultat:
        self.appels.append(audio)
        return Resultat(voix=True, langue="fr", proba_langue=0.9,
                        segments=[(1.0, 2.0, f"bloc {len(self.appels)}", -0.2)])


@pytest.fixture(scope="module")
def source(tmp_path_factory) -> tuple[Path, list[tuple[float, float]]]:
    """Morceaux d'original de 6 s coupés sans réencodage (`-c copy`), comme sur l'Edge."""
    dossier = tmp_path_factory.mktemp("original")
    # Petite image et qualité basse : chaque morceau reste sous la limite du client de test.
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=24",
           "-f", "lavfi", "-i", "sine=f=440:r=48000:d=24", "-c:v", "libx264", "-preset",
           "ultrafast", "-crf", "40", "-g", "20", "-c:a", "aac", "-b:a", "32k", "-f", "segment",
           "-segment_time", "6", "-segment_list", str(dossier / "liste.csv"),
           "-segment_list_type", "csv", "-reset_timestamps", "0", str(dossier / "orig_%06d.ts")]
    subprocess.run(cmd, check=True)  # noqa: S603
    with open(dossier / "liste.csv") as f:
        bornes = [(float(debut), float(fin) - float(debut)) for _, debut, fin in csv.reader(f)]
    return dossier, bornes


@pytest.fixture
def client(base: str, media: Path, travail: Path):
    """Comme le client commun, mais avec la limite de taille par défaut : un morceau MPEG-TS
    de 6 s dépasse 100 ko, même en 160×120."""
    settings = CloudSettings(database_url=base, media_dir=media, travail_dir=travail)
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def reserve(base: str):
    r = ouvrir_reserve(base, taille_max=4)
    yield r
    r.close()


def envoyer_morceaux(client: TestClient, source, numeros) -> None:
    dossier, bornes = source
    for n in numeros:
        corps = (dossier / f"orig_{n:06d}.ts").read_bytes()
        debut, duree = bornes[n]
        r = client.put(f"/api/v1/segments/{NODE}/{VIDEO}/original/{n}", content=corps, headers={
            "Content-Type": "video/mp2t", "X-VidP-Sha256": hashlib.sha256(corps).hexdigest(),
            "X-VidP-Duree-S": str(duree), "X-VidP-Debut-S": str(debut),
            "X-VidP-Reprise": "0", "X-VidP-Produit": "2026-12-14T09:01:48.412Z"})
        assert r.status_code == 201, r.text


def vider_la_file(reserve, media: Path, travail: Path, moteur: FauxMoteur) -> None:
    worker = Worker(reserve, {
        TYPE: CloudOnly(reserve, Stockage(media), DepotTravail(travail)),
        TYPE_RETRANSCRIPTION: Retranscription(reserve, moteur, travail),
    }, nom="w1", duree_limite_s=120)
    while worker.un_tour():
        pass


@pytestmark_ffmpeg
def test_chaine_cloud_only(client: TestClient, base: str, reserve, media: Path,
                           travail: Path, source) -> None:
    meta = json.loads((EXEMPLES / "video.json").read_text())
    meta |= {"traitement": "cloud", "bloc_audio_s": 10}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}", json=meta).status_code == 201
    _, bornes = source
    assert len(bornes) == 4

    # Morceau 2 en retard : les blocs après le morceau 1 attendent.
    envoyer_morceaux(client, source, [0, 1, 3])
    moteur = FauxMoteur()
    vider_la_file(reserve, media, travail, moteur)
    with psycopg.connect(base, row_factory=dict_row) as conn:
        segs = conn.execute("SELECT variante, numero, debut_s, duree_s FROM segments"
                            " ORDER BY variante, numero").fetchall()
        assert [(s["variante"], s["numero"]) for s in segs] == [
            ("360p", 0), ("360p", 1), ("360p", 3), ("480p", 0), ("480p", 1), ("480p", 3)]
        blocs = conn.execute("SELECT cle FROM travaux WHERE type = 'retranscription'"
                             " ORDER BY id").fetchall()
    assert [b["cle"] for b in blocs] == [f"{NODE}/{VIDEO}/0/opus"]  # [0, 10) seulement

    envoyer_morceaux(client, source, [2])
    vider_la_file(reserve, media, travail, moteur)
    fin = client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin",
                     json={"dernier_segment": 3, "fin": "2026-12-14T09:00:24.000Z"})
    assert fin.status_code == 201
    vider_la_file(reserve, media, travail, moteur)

    with psycopg.connect(base, row_factory=dict_row) as conn:
        etats = conn.execute("SELECT type, etat, count(*) AS n FROM travaux"
                             " GROUP BY type, etat ORDER BY type").fetchall()
        finales = conn.execute("SELECT bloc, debut_s, duree_s FROM sous_titres"
                               " WHERE version = 'finale' ORDER BY bloc").fetchall()
    assert [(e["type"], e["etat"], e["n"]) for e in etats] == [
        ("cloud-only", "fait", 5), ("retranscription", "fait", 3)]
    assert [(f["bloc"], f["debut_s"], f["duree_s"]) for f in finales] == [
        (0, 0.0, 10.0), (1, 10.0, 10.0), (2, 20.0, pytest.approx(4.0, abs=0.1))]

    # Blocs WAV 16 kHz mono de la bonne durée, dans le volume de travail.
    for bloc, duree in [(0, 10.0), (2, 4.0)]:
        with wave.open(str(travail / NODE / VIDEO / f"blocs/blk_{bloc:06d}.wav")) as w:
            assert (w.getframerate(), w.getnchannels()) == (16_000, 1)
            assert w.getnframes() / 16_000 == pytest.approx(duree, abs=0.1)

    # Listes HLS complètes et lisibles ; F5 lit la transcription finale.
    liste = media / NODE / VIDEO / "360p/index.m3u8"
    assert liste.read_text().count("#EXTINF") == 4
    assert "#EXT-X-ENDLIST" in liste.read_text()
    sonde = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
             str(liste)]
    sonde = subprocess.run(sonde, capture_output=True, text=True, check=True)  # noqa: S603
    assert float(sonde.stdout) == pytest.approx(24.0, abs=0.5)
    detail = client.get(f"/api/v1/videos/{NODE}/{VIDEO}").json()
    assert [r["texte"] for r in detail["transcription"]] == ["bloc 1", "bloc 2", "bloc 3"]


@pytestmark_ffmpeg
def test_rejouer_ne_refait_rien(client: TestClient, base: str, reserve, media: Path,
                                travail: Path, source) -> None:
    meta = json.loads((EXEMPLES / "video.json").read_text()) | {"traitement": "cloud"}
    client.put(f"/api/v1/videos/{NODE}/{VIDEO}", json=meta)
    envoyer_morceaux(client, source, [0])
    traitement = CloudOnly(reserve, Stockage(media), DepotTravail(travail))
    with psycopg.connect(base, row_factory=dict_row) as conn:
        travail_row = conn.execute("SELECT * FROM travaux").fetchone()
    from cloud.travaux import Travail
    t = Travail(travail_row["id"], TYPE, travail_row["cle"], travail_row["video_id"],
                travail_row["donnees"], 1, 3, travail_row["disponible"], "w1")
    assert traitement(t)["publies"] == ["360p", "480p"]
    segment = (media / NODE / VIDEO / "360p/seg_000000.ts").read_bytes()
    assert traitement(t) == {"publies": [], "blocs": []}
    assert (media / NODE / VIDEO / "360p/seg_000000.ts").read_bytes() == segment


def test_video_en_traitement_edge_refusee(client: TestClient, reserve, media: Path,
                                          travail: Path) -> None:
    client.put(f"/api/v1/videos/{NODE}/{VIDEO}",
               json=json.loads((EXEMPLES / "video.json").read_text()))
    from cloud.travaux import Travail
    donnees = {"node": NODE, "video": VIDEO, "numero": 0, "reprise": 0, "debut_s": 0.0,
               "duree_s": 6.0, "chemin": f"{NODE}/{VIDEO}/original/orig_000000.ts"}
    t = Travail(1, TYPE, f"{NODE}/{VIDEO}/0/original", 1, donnees, 1, 3, None, "w1")
    with pytest.raises(ValueError, match="traitement cloud"):
        CloudOnly(reserve, Stockage(media), DepotTravail(travail))(t)

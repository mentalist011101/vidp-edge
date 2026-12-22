"""Retranscription au Cloud (cloud/retranscription.py) : version finale idempotente, moteur."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from cloud.db import ouvrir_reserve
from cloud.retranscription import (
    TYPE,
    Bloc,
    MoteurWhisper,
    Resultat,
    Retranscription,
    cle,
    enfiler_retranscription,
    sous_titres,
)
from cloud.worker import TRAITEMENTS, Worker
from common.contrat import SousTitres

EXEMPLES = Path(__file__).resolve().parents[2] / "common" / "exemples"
NODE, VIDEO = "edge-a", "cam1-20261214-090000"


class FauxMoteur:
    nom = "faux-turbo"

    def __init__(self, resultat: Resultat) -> None:
        self.resultat = resultat
        self.appels: list[Path] = []

    def transcrire(self, audio: Path) -> Resultat:
        self.appels.append(audio)
        return self.resultat


PAROLE = Resultat(voix=True, langue="fr", proba_langue=0.97,
                  segments=[(0.5, 3.25, "Bonjour à tous.", -0.21),
                            (4.0, 6.0, "Deuxième phrase.", -0.35)])


@pytest.fixture
def conn(base: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(base, row_factory=dict_row, autocommit=True) as c:
        yield c


@pytest.fixture
def reserve(base: str):
    r = ouvrir_reserve(base, taille_max=4)
    yield r
    r.close()


@pytest.fixture
def video_id(client: TestClient, conn) -> int:
    """Une vidéo reçue par le PUT du contrat, avec le brouillon du bloc 3."""
    meta = json.loads((EXEMPLES / "video.json").read_text())
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}", json=meta).status_code == 201
    st = json.loads((EXEMPLES / "sous-titres.json").read_text())
    assert client.put(f"/api/v1/sous-titres/{NODE}/{VIDEO}/{st['bloc']}", json=st).status_code \
        == 201
    return conn.execute("SELECT id FROM videos").fetchone()["id"]


def bloc(numero: int = 3, chemin: str = "edge-a/v/opus/blk_000003.opus") -> Bloc:
    return Bloc(node=NODE, video=VIDEO, bloc=numero, reprise=0, debut_s=90.0, duree_s=30.0,
                chemin=chemin)


@pytest.fixture
def travail_dir(tmp_path: Path) -> Path:
    fichier = tmp_path / "edge-a/v/opus/blk_000003.opus"
    fichier.parent.mkdir(parents=True)
    fichier.write_bytes(b"audio")
    return tmp_path


def test_sous_titres_temps_ramenes_a_la_video() -> None:
    st = sous_titres(bloc(), PAROLE, modele="turbo", calcul_s=12.3456)
    assert isinstance(st, SousTitres)
    assert (st.version, st.modele, st.voix, st.langue, st.calcul_s) \
        == ("finale", "turbo", True, "fr", 12.346)
    assert [(s.debut_s, s.fin_s, s.texte) for s in st.segments] \
        == [(90.5, 93.25, "Bonjour à tous."), (94.0, 96.0, "Deuxième phrase.")]


def test_sous_titres_sans_voix() -> None:
    st = sous_titres(bloc(), Resultat(voix=False, langue="fr", proba_langue=0.4),
                     modele="turbo", calcul_s=0.1)
    assert (st.voix, st.langue, st.proba_langue, st.segments) == (False, None, None, [])


def test_cle_du_travail() -> None:
    assert cle(NODE, VIDEO, 3) == f"{NODE}/{VIDEO}/3/opus"


def test_version_finale_inscrite_et_lue_par_f5(client, conn, reserve, video_id,
                                               travail_dir) -> None:
    moteur = FauxMoteur(PAROLE)
    enfiler_retranscription(conn, video_id, bloc())
    worker = Worker(reserve, {TYPE: Retranscription(reserve, moteur, travail_dir)}, nom="w1",
                    duree_limite_s=60)
    assert worker.un_tour() is True
    assert moteur.appels == [travail_dir / "edge-a/v/opus/blk_000003.opus"]
    lg = conn.execute("SELECT etat, resultat FROM travaux").fetchone()
    assert lg["etat"] == "fait"
    assert lg["resultat"]["inscrit"] is True and lg["resultat"]["repliques"] == 2
    detail = client.get(f"/api/v1/videos/{NODE}/{VIDEO}").json()
    assert [(r["texte"], r["version"]) for r in detail["transcription"]] \
        == [("Bonjour à tous.", "finale"), ("Deuxième phrase.", "finale")]


def test_bloc_recu_par_put_audio_puis_retranscrit(client, conn, reserve, video_id,
                                                   travail: Path) -> None:
    """Chaîne du contrat F4 : PUT /api/v1/audio/… met le travail en file, le worker le fait."""
    corps = b"bloc-opus"
    r = client.put(f"/api/v1/audio/{NODE}/{VIDEO}/3", content=corps, headers={
        "Content-Type": "audio/ogg", "X-VidP-Sha256": hashlib.sha256(corps).hexdigest(),
        "X-VidP-Duree-S": "30", "X-VidP-Debut-S": "90", "X-VidP-Reprise": "0",
        "X-VidP-Produit": "2026-12-14T09:02:14.087Z"})
    assert r.status_code == 201
    moteur = FauxMoteur(PAROLE)
    worker = Worker(reserve, {TYPE: Retranscription(reserve, moteur, travail)}, nom="w1",
                    duree_limite_s=60)
    assert worker.un_tour() is True
    assert moteur.appels == [travail / NODE / VIDEO / "opus/blk_000003.opus"]
    detail = client.get(f"/api/v1/videos/{NODE}/{VIDEO}").json()
    assert {r["version"] for r in detail["transcription"]} == {"finale"}


def test_idempotent_sans_relancer_le_modele(conn, reserve, video_id, travail_dir) -> None:
    moteur = FauxMoteur(PAROLE)
    traitement = Retranscription(reserve, moteur, travail_dir)
    enfiler_retranscription(conn, video_id, bloc())
    worker = Worker(reserve, {TYPE: traitement}, nom="w1", duree_limite_s=60)
    worker.un_tour()
    # Le même travail rejoué (par exemple après une durée limite dépassée) : rien n'est refait.
    conn.execute("UPDATE travaux SET etat = 'en_attente', disponible = now(), fini = NULL")
    assert worker.un_tour() is True
    assert len(moteur.appels) == 1
    assert conn.execute("SELECT resultat FROM travaux").fetchone()["resultat"] \
        == {"deja_fait": True}
    assert conn.execute("SELECT count(*) AS n FROM sous_titres WHERE version = 'finale'"
                        ).fetchone()["n"] == 1


def test_enfiler_deux_fois_un_seul_travail(conn, video_id) -> None:
    assert enfiler_retranscription(conn, video_id, bloc()) is not None
    assert enfiler_retranscription(conn, video_id, bloc()) is None


def test_video_inconnue_echoue(conn, reserve, travail_dir) -> None:
    from cloud.travaux import enfiler

    enfiler(conn, TYPE, cle(NODE, VIDEO, 3), donnees=bloc().model_dump(), max_tentatives=1)
    worker = Worker(reserve, {TYPE: Retranscription(reserve, FauxMoteur(PAROLE), travail_dir)},
                    nom="w1", duree_limite_s=60)
    worker.un_tour()
    lg = conn.execute("SELECT etat, derniere_erreur FROM travaux").fetchone()
    assert lg["etat"] == "echec" and "inconnue au Cloud" in lg["derniere_erreur"]


def test_chemin_hors_du_volume_refuse(conn, reserve, video_id, travail_dir) -> None:
    moteur = FauxMoteur(PAROLE)
    enfiler_retranscription(conn, video_id, bloc(chemin="../../etc/passwd"))
    conn.execute("UPDATE travaux SET max_tentatives = 1")
    Worker(reserve, {TYPE: Retranscription(reserve, moteur, travail_dir)}, nom="w1",
           duree_limite_s=60).un_tour()
    lg = conn.execute("SELECT etat, derniere_erreur FROM travaux").fetchone()
    assert lg["etat"] == "echec" and "hors du volume" in lg["derniere_erreur"]
    assert moteur.appels == []


def test_type_connu_du_worker() -> None:
    assert TYPE in TRAITEMENTS


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)")
@pytest.mark.parametrize("extension, codec", [("ogg", ["-c:a", "libopus", "-b:a", "24k"]),
                                              ("wav", ["-c:a", "pcm_s16le"])])
def test_moteur_sans_voix_ne_charge_pas_le_modele(tmp_path: Path, extension: str,
                                                  codec: list[str]) -> None:
    """Décodage (Opus comme WAV) et VAD réels ; un bloc sans parole n'a pas besoin du modèle."""
    audio = tmp_path / f"blk.{extension}"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",  # noqa: S603, S607
                    "anoisesrc=d=5:c=pink:a=0.01", "-ac", "1", "-ar", "48000", *codec,
                    str(audio)], check=True)
    moteur = MoteurWhisper("modele-absent", dossier_modeles=tmp_path)
    assert moteur.transcrire(audio) == Resultat(voix=False)
    assert moteur._whisper is None

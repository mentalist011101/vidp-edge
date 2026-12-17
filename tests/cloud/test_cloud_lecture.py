"""API de lecture du Cloud (cloud/lecture.py, F5) : champs, état, retard, transcription, CORS."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from cloud.app import create_app
from cloud.lecture import VideoDetail, VideoResume
from cloud.settings import CloudSettings
from common.contrat import SousTitres

EXEMPLES = Path(__file__).parents[2] / "common" / "exemples"
NODE, VIDEO = "edge-a", "cam1-20261214-090000"
DEBUT = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)  # « debut » de common/exemples/video.json


def put_video(client: TestClient, **changements: object) -> None:
    meta = {**json.loads((EXEMPLES / "video.json").read_text()), **changements}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}", json=meta).status_code == 201


def put_segment(client: TestClient, numero: int, variante: str = "360p", reprise: int = 0,
                duree_s: float = 6.0) -> None:
    corps = f"{variante}-{numero}".encode()
    entetes = {
        "X-VidP-Sha256": hashlib.sha256(corps).hexdigest(),
        "X-VidP-Duree-S": str(duree_s),
        "X-VidP-Debut-S": str(6.0 * numero),
        "X-VidP-Reprise": str(reprise),
        "X-VidP-Produit": "2026-12-14T09:01:48.412Z",
    }
    reponse = client.put(f"/api/v1/segments/{NODE}/{VIDEO}/{variante}/{numero}",
                         content=corps, headers=entetes)
    assert reponse.status_code == 201


def put_st(client: TestClient, bloc: int, **changements: object) -> None:
    st = {**json.loads((EXEMPLES / "sous-titres.json").read_text()), "bloc": bloc,
          "debut_s": 30.0 * bloc, **changements}
    SousTitres.model_validate(st)
    assert client.put(f"/api/v1/sous-titres/{NODE}/{VIDEO}/{bloc}", json=st).status_code == 201


def put_fin(client: TestClient, dernier: int) -> None:
    fin = {"dernier_segment": dernier, "fin": "2026-12-14T09:05:00.000Z"}
    assert client.put(f"/api/v1/videos/{NODE}/{VIDEO}/fin", json=fin).status_code == 201


def retard_attendu(fin_s: float) -> float:
    return (datetime.now(UTC) - DEBUT).total_seconds() - fin_s


def liste(client: TestClient) -> list[dict]:
    reponse = client.get("/api/v1/videos")
    assert reponse.status_code == 200
    return reponse.json()


def detail(client: TestClient) -> dict:
    reponse = client.get(f"/api/v1/videos/{NODE}/{VIDEO}")
    assert reponse.status_code == 200
    return reponse.json()


# --- Comparaison aux exemples du contrat -------------------------------------------------


@pytest.mark.parametrize(("nom", "modele"),
                         [("api-videos.json", VideoResume), ("api-video.json", VideoDetail)])
def test_exemples_du_contrat_valides(nom: str, modele: type) -> None:
    donnees = json.loads((EXEMPLES / nom).read_text())
    for element in donnees if isinstance(donnees, list) else [donnees]:
        assert modele.model_validate(element).model_dump() == element


def test_reponses_memes_champs_que_les_exemples(client: TestClient) -> None:
    put_video(client)
    put_st(client, 3)
    [exemple_liste] = json.loads((EXEMPLES / "api-videos.json").read_text())
    exemple_detail = json.loads((EXEMPLES / "api-video.json").read_text())
    [ligne] = liste(client)
    assert ligne.keys() == exemple_liste.keys()
    reponse = detail(client)
    assert reponse.keys() == exemple_detail.keys()
    assert reponse["transcription"][0].keys() == exemple_detail["transcription"][0].keys()
    # Mêmes valeurs que l'exemple pour tout ce qui ne dépend pas de l'heure.
    for champ in ("id", "titre", "site", "etat", "debut", "duree_s", "langue", "hls",
                  "transcription"):
        assert reponse[champ] == exemple_detail[champ], champ


# --- Liste -------------------------------------------------------------------------------


def test_liste_vide(client: TestClient) -> None:
    assert liste(client) == []


def test_video_sans_segment(client: TestClient) -> None:
    put_video(client)
    [ligne] = liste(client)
    assert ligne["id"] == f"{NODE}/{VIDEO}"
    assert ligne["etat"] == "en_cours"
    assert ligne["duree_s"] is None
    assert ligne["langue"] is None
    assert ligne["retard_s"] == pytest.approx(retard_attendu(0.0), abs=5)


def test_retard_compte_la_suite_continue_de_la_variante_la_plus_avancee(
    client: TestClient,
) -> None:
    put_video(client)
    for numero in (0, 1, 3):  # le 2 manque : la suite continue s'arrête à la fin du 1 (12 s)
        put_segment(client, numero, "360p")
    put_segment(client, 0, "480p")
    [ligne] = liste(client)
    assert ligne["retard_s"] == pytest.approx(retard_attendu(12.0), abs=5)
    assert ligne["retard_s"] == round(ligne["retard_s"], 1)


def test_traitee_quand_fin_recue_et_toutes_les_variantes_completes(client: TestClient) -> None:
    put_video(client)
    for variante in ("360p", "480p"):
        put_segment(client, 0, variante)
        put_segment(client, 1, variante, reprise=1, duree_s=4.5)
    put_fin(client, 1)
    [ligne] = liste(client)
    assert ligne["etat"] == "traitee"
    assert ligne["duree_s"] == 10.5
    assert ligne["retard_s"] is None


def test_en_cours_tant_qu_une_variante_est_incomplete(client: TestClient) -> None:
    put_video(client)
    put_segment(client, 0, "360p")
    put_segment(client, 1, "360p")
    put_segment(client, 0, "480p")
    put_fin(client, 1)
    [ligne] = liste(client)
    assert ligne["etat"] == "en_cours"
    assert ligne["duree_s"] is None


def test_liste_plus_recente_d_abord(client: TestClient) -> None:
    put_video(client)
    autre = {**json.loads((EXEMPLES / "video.json").read_text()), "video": "cam1-20261215-090000",
             "debut": "2026-12-15T09:00:00.000Z"}
    assert client.put(f"/api/v1/videos/{NODE}/cam1-20261215-090000", json=autre).status_code == 201
    assert [v["id"] for v in liste(client)] == [f"{NODE}/cam1-20261215-090000", f"{NODE}/{VIDEO}"]


# --- Détail et transcription -------------------------------------------------------------


def test_detail_video_inconnue_404(client: TestClient) -> None:
    reponse = client.get(f"/api/v1/videos/{NODE}/{VIDEO}")
    assert reponse.status_code == 404
    assert reponse.json()["erreur"] == "video_inconnue"


def test_transcription_triee_sans_les_blocs_sans_voix(client: TestClient) -> None:
    put_video(client)
    phrase = {"texte": "Deuxième.", "logprob": -0.2}
    put_st(client, 4, segments=[{"debut_s": 121.0, "fin_s": 123.0, **phrase}])
    put_st(client, 3)
    put_st(client, 5, voix=False, langue=None, proba_langue=None, segments=[])
    transcription = detail(client)["transcription"]
    assert [r["t"] for r in transcription] == [90.42, 121.0]
    assert detail(client)["hls"] == f"/media/{NODE}/{VIDEO}/maitre.m3u8"


def test_version_finale_remplace_le_brouillon(client: TestClient, base: str) -> None:
    """La version finale (retranscription au Cloud, S3) est inscrite par les workers ; elle
    prend la place du brouillon du même bloc."""
    put_video(client)
    put_st(client, 3)
    with psycopg.connect(base) as conn:
        conn.execute(
            "INSERT INTO sous_titres SELECT video_id, bloc, 'finale', reprise, debut_s, duree_s,"
            " 'large-v3-turbo', voix, 'en', proba_langue, incertain, calcul_s,"
            " '[{\"debut_s\": 90.5, \"fin_s\": 93.0, \"texte\": \"Hello.\", \"logprob\": -0.1}]',"
            " empreinte, produit, recu FROM sous_titres WHERE bloc = 3"
        )
    reponse = detail(client)
    assert reponse["transcription"] == [
        {"t": 90.5, "fin": 93.0, "texte": "Hello.", "langue": "en", "version": "finale"}
    ]
    assert reponse["langue"] == "en"


def test_langue_la_plus_frequente(client: TestClient) -> None:
    put_video(client)
    put_st(client, 0, langue="en")
    put_st(client, 1)
    put_st(client, 2)
    assert liste(client)[0]["langue"] == "fr"


# --- CORS --------------------------------------------------------------------------------


def test_cors_autorise_l_origine_configuree(base: str, media: Path) -> None:
    settings = CloudSettings(database_url=base, media_dir=media,
                             cors_origins="http://localhost:5173")
    with TestClient(create_app(settings)) as client:
        reponse = client.get("/api/v1/videos", headers={"Origin": "http://localhost:5173"})
        autre = client.get("/api/v1/videos", headers={"Origin": "http://ailleurs.example"})
    assert reponse.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-origin" not in autre.headers


def test_sans_cors_par_defaut(client: TestClient) -> None:
    reponse = client.get("/api/v1/videos", headers={"Origin": "http://localhost:5173"})
    assert "access-control-allow-origin" not in reponse.headers

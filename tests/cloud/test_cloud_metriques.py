"""Métriques du Cloud (cloud/metriques.py) : une mesure par étape, refus compris (D8, S4-1)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from cloud.db import ouvrir_reserve
from cloud.metriques import CollecteurTravaux, observer_reception, variante_du_chemin
from cloud.worker import Worker

EXEMPLES = Path(__file__).resolve().parents[2] / "common" / "exemples"
NODE, VIDEO = "edge-a", "cam1-20261214-090000"


def valeur(nom: str, **etiquettes: str) -> float:
    return REGISTRY.get_sample_value(nom, etiquettes) or 0.0


def put_video(client: TestClient, video: str = VIDEO):
    meta = json.loads((EXEMPLES / "video.json").read_text()) | {"video": video}
    return client.put(f"/api/v1/videos/{NODE}/{video}", json=meta)


def put_segment(client: TestClient, corps: bytes, *, video: str = VIDEO, numero: int = 0,
                produit: str = "2026-12-14T09:01:48.412Z", **entetes: str):
    return client.put(f"/api/v1/segments/{NODE}/{video}/360p/{numero}", content=corps,
                      headers={"X-VidP-Sha256": hashlib.sha256(corps).hexdigest(),
                               "X-VidP-Duree-S": "6", "X-VidP-Debut-S": "0",
                               "X-VidP-Reprise": "0", "X-VidP-Produit": produit} | entetes)


@pytest.mark.parametrize(("chemin", "variante"), [
    ("/api/v1/segments/edge-a/v/480p/3", "480p"),
    ("/api/v1/segments/edge-a/v/original/3", "original"),
    ("/api/v1/audio/edge-a/v/3", "opus"),
    ("/api/v1/sous-titres/edge-a/v/3", "st"),
    ("/api/v1/videos/edge-a/v", "video"),
    ("/api/v1/videos/edge-a/v/fin", "fin"),
    ("/api/v1/inconnu", "autre"),
])
def test_variante_du_chemin(chemin: str, variante: str) -> None:
    assert variante_du_chemin(chemin) == variante


def test_reception_comptee_avec_octets_et_delai(client: TestClient) -> None:
    avant = {
        "cree": valeur("vidp_cloud_recus_total", variante="360p", issue="cree"),
        "deja": valeur("vidp_cloud_recus_total", variante="360p", issue="deja_recu"),
        "octets": valeur("vidp_cloud_octets_recus_total", variante="360p"),
        "delais": valeur("vidp_cloud_reception_delai_secondes_count", variante="360p"),
        "video": valeur("vidp_cloud_recus_total", variante="video", issue="cree"),
    }
    assert put_video(client).status_code == 201
    produit = (datetime.now(UTC) - timedelta(seconds=40)).isoformat(timespec="milliseconds")
    assert put_segment(client, b"ts" * 50, produit=produit.replace("+00:00", "Z")).status_code \
        == 201
    assert put_segment(client, b"ts" * 50).status_code == 200  # rejeu : ni octets ni délai
    assert valeur("vidp_cloud_recus_total", variante="360p", issue="cree") == avant["cree"] + 1
    assert valeur("vidp_cloud_recus_total", variante="360p", issue="deja_recu") \
        == avant["deja"] + 1
    assert valeur("vidp_cloud_octets_recus_total", variante="360p") == avant["octets"] + 100
    assert valeur("vidp_cloud_reception_delai_secondes_count", variante="360p") \
        == avant["delais"] + 1
    # Le délai observé (environ 40 s) tombe dans la borne de 60 s, pas dans celle de 30 s.
    assert valeur("vidp_cloud_reception_delai_secondes_bucket", variante="360p", le="60.0") \
        > valeur("vidp_cloud_reception_delai_secondes_bucket", variante="360p", le="30.0")
    assert valeur("vidp_cloud_recus_total", variante="video", issue="cree") == avant["video"] + 1


@pytest.mark.parametrize(("preparer", "code"), [
    (lambda c: None, "video_inconnue"),
    (lambda c: (put_video(c), put_segment(c, b"a")), "conflit"),
])
def test_refus_comptes_avec_le_code_du_contrat(client: TestClient, preparer, code: str) -> None:
    preparer(client)
    avant = valeur("vidp_cloud_recus_total", variante="360p", issue=code)
    assert put_segment(client, b"b").status_code in (404, 409)
    assert valeur("vidp_cloud_recus_total", variante="360p", issue=code) == avant + 1


def test_requete_invalide_comptee(client: TestClient) -> None:
    avant = valeur("vidp_cloud_recus_total", variante="360p", issue="invalide")
    assert put_segment(client, b"a", **{"X-VidP-Duree-S": "-1"}).status_code == 422
    assert valeur("vidp_cloud_recus_total", variante="360p", issue="invalide") == avant + 1


def test_lecture_non_comptee(client: TestClient) -> None:
    avant = valeur("vidp_cloud_recus_total", variante="video", issue="video_inconnue")
    assert client.get(f"/api/v1/videos/{NODE}/absente").status_code == 404
    assert valeur("vidp_cloud_recus_total", variante="video", issue="video_inconnue") == avant


def test_delai_negatif_ramene_a_zero() -> None:
    avant = valeur("vidp_cloud_reception_delai_secondes_bucket", variante="essai", le="0.1")
    recu = datetime.now(UTC)
    observer_reception("essai", "cree", produit=recu + timedelta(seconds=3), recu=recu)
    assert valeur("vidp_cloud_reception_delai_secondes_bucket", variante="essai", le="0.1") \
        == avant + 1


def test_point_metrics_avec_la_file_de_travaux(client: TestClient) -> None:
    assert put_video(client).status_code == 201
    corps = b"opus"
    r = client.put(f"/api/v1/audio/{NODE}/{VIDEO}/3", content=corps, headers={
        "X-VidP-Sha256": hashlib.sha256(corps).hexdigest(), "X-VidP-Duree-S": "30",
        "X-VidP-Debut-S": "90", "X-VidP-Reprise": "0",
        "X-VidP-Produit": "2026-12-14T09:02:14.087Z"})
    assert r.status_code == 201
    texte = client.get("/metrics").text
    assert 'vidp_cloud_travaux{etat="en_attente",type="retranscription"} 1.0' in texte
    assert "vidp_cloud_recus_total" in texte
    assert "vidp_cloud_reception_delai_secondes_bucket" in texte


def test_collecteur_base_injoignable_ne_casse_pas_metrics() -> None:
    reserve = ouvrir_reserve("postgresql://vidp@127.0.0.1:1/absente", taille_max=1)
    try:
        assert list(CollecteurTravaux(reserve, delai_s=0.5).collect()) == []
    finally:
        reserve.close()


def test_worker_mesure_attente_et_duree(base: str) -> None:
    reserve = ouvrir_reserve(base, taille_max=2)
    try:
        from cloud.travaux import enfiler

        with reserve.connection() as conn:
            enfiler(conn, "mesure", "ok")
            enfiler(conn, "mesure", "ko")

        def traiter(travail):
            if travail.cle == "ko":
                raise RuntimeError("échec voulu")
            return {}

        avant = {
            "attente": valeur("vidp_cloud_travail_attente_secondes_count", type="mesure"),
            "fait": valeur("vidp_cloud_travail_duree_secondes_count", type="mesure",
                           issue="fait"),
            "echec": valeur("vidp_cloud_travail_duree_secondes_count", type="mesure",
                            issue="echec"),
        }
        worker = Worker(reserve, {"mesure": traiter}, nom="w1", duree_limite_s=60)
        assert worker.un_tour() and worker.un_tour()
    finally:
        reserve.close()
    assert valeur("vidp_cloud_travail_attente_secondes_count", type="mesure") \
        == avant["attente"] + 2
    assert valeur("vidp_cloud_travail_duree_secondes_count", type="mesure", issue="fait") \
        == avant["fait"] + 1
    assert valeur("vidp_cloud_travail_duree_secondes_count", type="mesure", issue="echec") \
        == avant["echec"] + 1

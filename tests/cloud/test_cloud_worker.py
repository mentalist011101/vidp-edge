"""Worker du Cloud (cloud/worker.py) : boucle de travail, échecs, arrêt, santé."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from cloud.db import ouvrir_reserve
from cloud.settings import CloudSettings
from cloud.travaux import Travail, enfiler, liberer_expires, prendre
from cloud.worker import Worker, choisir_traitements, create_health_app


@pytest.fixture
def conn(base: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(base, row_factory=dict_row, autocommit=True) as c:
        yield c


@pytest.fixture
def reserve(base: str):
    r = ouvrir_reserve(base, taille_max=4)
    yield r
    r.close()


def etats(conn: psycopg.Connection) -> dict[str, str]:
    return {lg["cle"]: lg["etat"] for lg in conn.execute("SELECT cle, etat FROM travaux")}


def nouveau(reserve, traitements, nom: str = "w1", **reglages) -> Worker:
    return Worker(reserve, traitements, nom=nom, duree_limite_s=60, attente_vide_s=0.05,
                  **reglages)


def test_travail_fait_avec_son_resultat(reserve, conn) -> None:
    enfiler(conn, "essai", "a", donnees={"x": 2})
    worker = nouveau(reserve, {"essai": lambda t: {"double": t.donnees["x"] * 2}})
    assert worker.un_tour() is True
    lg = conn.execute("SELECT etat, resultat, worker FROM travaux").fetchone()
    assert lg == {"etat": "fait", "resultat": {"double": 4}, "worker": "w1"}
    assert worker.un_tour() is False  # file vide


def test_echec_rendu_a_la_file_puis_definitif(reserve, conn) -> None:
    def casse(travail: Travail) -> None:
        raise RuntimeError(f"bloc {travail.cle} illisible")

    enfiler(conn, "essai", "a", max_tentatives=2)
    worker = nouveau(reserve, {"essai": casse}, reprise_base_s=0, reprise_plafond_s=0)
    assert worker.un_tour() is True
    lg = conn.execute("SELECT etat, derniere_erreur FROM travaux").fetchone()
    assert lg == {"etat": "en_attente", "derniere_erreur": "RuntimeError: bloc a illisible"}
    assert worker.un_tour() is True
    assert etats(conn) == {"a": "echec"}


def test_attente_apres_echec_appliquee(reserve, conn) -> None:
    enfiler(conn, "essai", "a")
    worker = nouveau(reserve, {"essai": lambda t: 1 / 0}, reprise_base_s=3600,
                     reprise_plafond_s=7200)
    worker.un_tour()
    assert worker.un_tour() is False  # le travail échoué attend
    attente = conn.execute("SELECT disponible - now() AS d FROM travaux").fetchone()["d"]
    assert attente.total_seconds() > 3500


def test_sans_traitement_libere_quand_meme_les_expires(reserve, conn) -> None:
    id_ = enfiler(conn, "essai", "a")
    prendre(conn, ["essai"], "mort", 60)
    conn.execute("UPDATE travaux SET echeance = now() - interval '1 second' WHERE id = %s", (id_,))
    assert nouveau(reserve, {}).un_tour() is False
    assert etats(conn) == {"a": "en_attente"}


def test_resultat_en_retard_ignore(reserve, conn, base: str) -> None:
    """Le travail expire et un autre worker le reprend pendant le traitement du premier."""
    id_ = enfiler(conn, "essai", "a")

    def lent(travail: Travail) -> dict:
        # Adresse de la base, pas conn.info.dsn : psycopg en retire le mot de passe.
        with psycopg.connect(base, row_factory=dict_row, autocommit=True) as autre:
            autre.execute("UPDATE travaux SET echeance = now() - interval '1 second'"
                          " WHERE id = %s", (travail.id,))
            liberer_expires(autre)
            assert prendre(autre, ["essai"], "w2", 60).id == travail.id
        return {"par": "w1"}

    nouveau(reserve, {"essai": lent}).un_tour()
    lg = conn.execute("SELECT etat, worker, resultat FROM travaux WHERE id = %s",
                      (id_,)).fetchone()
    assert lg == {"etat": "en_cours", "worker": "w2", "resultat": None}


def test_deux_workers_chaque_travail_une_seule_fois(reserve, conn) -> None:
    for i in range(30):
        enfiler(conn, "essai", f"k{i}")
    faits: list[str] = []
    verrou = threading.Lock()

    def traiter(travail: Travail) -> None:
        time.sleep(0.005)
        with verrou:
            faits.append(travail.cle)

    arret = threading.Event()
    workers = [nouveau(reserve, {"essai": traiter}, nom=f"w{i}") for i in range(2)]
    fils = [threading.Thread(target=w.tourner, args=(arret,)) for w in workers]
    for f in fils:
        f.start()
    limite = time.monotonic() + 20
    while len(faits) < 30 and time.monotonic() < limite:
        time.sleep(0.05)
    arret.set()
    for f in fils:
        f.join(timeout=5)
        assert not f.is_alive()
    assert sorted(faits) == sorted(f"k{i}" for i in range(30))
    assert set(etats(conn).values()) == {"fait"}
    assert {lg["worker"] for lg in conn.execute("SELECT worker FROM travaux")} <= {"w0", "w1"}


def test_arret_finit_le_travail_en_cours(reserve, conn) -> None:
    enfiler(conn, "essai", "a")
    commence = threading.Event()
    arret = threading.Event()

    def traiter(travail: Travail) -> None:
        commence.set()
        time.sleep(0.3)

    fil = threading.Thread(target=nouveau(reserve, {"essai": traiter}).tourner, args=(arret,))
    fil.start()
    assert commence.wait(5)
    arret.set()  # pendant le traitement
    fil.join(timeout=5)
    assert not fil.is_alive()
    assert etats(conn) == {"a": "fait"}


def test_base_injoignable_ne_tue_pas_la_boucle(base: str) -> None:
    reserve = ouvrir_reserve("postgresql://vidp@127.0.0.1:1/absente?connect_timeout=1",
                             taille_max=1)
    reserve.timeout = 0.5  # attente d'une connexion de la réserve
    arret = threading.Event()
    fil = threading.Thread(target=nouveau(reserve, {"essai": lambda t: None}).tourner,
                           args=(arret,))
    fil.start()
    time.sleep(1.5)
    assert fil.is_alive()
    arret.set()
    fil.join(timeout=5)
    assert not fil.is_alive()
    reserve.close()


def test_choisir_traitements() -> None:
    connus = {"a": lambda t: None, "b": lambda t: None}
    assert choisir_traitements("", connus) == {}
    assert list(choisir_traitements(" b , a ", connus)) == ["b", "a"]
    with pytest.raises(ValueError, match="inconnu"):
        choisir_traitements("a,c", connus)


def test_sante(base: str) -> None:
    with TestClient(create_health_app(CloudSettings(database_url=base))) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200
    with TestClient(create_health_app(CloudSettings(database_url=None))) as client:
        assert client.get("/readyz").status_code == 503


def test_processus_s_arrete_proprement_sur_sigterm(base: str) -> None:
    """python -m cloud.worker : SIGTERM laisse finir la boucle (code de sortie 0).

    Avec uvicorn.run dans le fil principal, uvicorn relance SIGTERM après son propre arrêt et
    le processus meurt (code -15) avant la fin du travail en cours.
    """
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "CLOUD_DATABASE_URL": base, "CLOUD_HTTP_HOST": "127.0.0.1",
           "CLOUD_HTTP_PORT": str(port), "CLOUD_WORKER_ATTENTE_S": "0.2"}
    proc = subprocess.Popen([sys.executable, "-m", "cloud.worker"], env=env,  # noqa: S603
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        limite = time.monotonic() + 20
        while time.monotonic() < limite:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/readyz",  # noqa: S310
                                            timeout=1) as reponse:
                    if reponse.status == 200:
                        break
            except OSError:
                time.sleep(0.2)
        proc.send_signal(signal.SIGTERM)
        sortie, _ = proc.communicate(timeout=15)
    finally:
        proc.kill()
    assert proc.returncode == 0, sortie
    assert '"msg": "worker arrêté"' in sortie

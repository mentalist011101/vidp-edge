"""File de travaux PostgreSQL (cloud/travaux.py) : prise exclusive, durée limite, échecs."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import psycopg
import pytest
from psycopg.rows import dict_row

from cloud.travaux import (
    attente_apres_echec,
    compter,
    echouer,
    enfiler,
    liberer_expires,
    prendre,
    terminer,
)


@pytest.fixture
def conn(base: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(base, row_factory=dict_row, autocommit=True) as c:
        yield c


def ligne(conn: psycopg.Connection, id_: int) -> dict:
    return conn.execute("SELECT * FROM travaux WHERE id = %s", (id_,)).fetchone()


def expirer(conn: psycopg.Connection, id_: int) -> None:
    """Fait comme si la durée limite était passée (sans attendre)."""
    conn.execute("UPDATE travaux SET echeance = now() - interval '1 second' WHERE id = %s", (id_,))


def test_enfiler_une_seule_fois_par_cle(conn) -> None:
    id_ = enfiler(conn, "essai", "edge-a/v/3/audio", donnees={"bloc": 3})
    assert id_ is not None
    assert enfiler(conn, "essai", "edge-a/v/3/audio", donnees={"bloc": 99}) is None
    assert enfiler(conn, "autre", "edge-a/v/3/audio") is not None  # autre type, autre travail
    assert conn.execute("SELECT count(*) AS n FROM travaux").fetchone()["n"] == 2
    assert ligne(conn, id_)["donnees"] == {"bloc": 3}


def test_type_invalide_refuse(conn) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        enfiler(conn, "Pas Valide", "x")


def test_type_avec_trait_d_union_accepte(conn) -> None:
    # Nom du contrat F4 (INTERFACES.md, section 7) pour le mode Cloud-only.
    assert enfiler(conn, "cloud-only", "edge-a/v/0/original") is not None


def test_prise_rend_le_temps_d_attente(conn) -> None:
    enfiler(conn, "essai", "a")
    conn.execute("UPDATE travaux SET disponible = now() - interval '42 seconds'")
    travail = prendre(conn, ["essai"], "w1", 60)
    assert 42 <= travail.attente_s < 50


def test_prendre_par_priorite_puis_anciennete(conn) -> None:
    a = enfiler(conn, "essai", "a")
    b = enfiler(conn, "essai", "b", priorite=5)
    c = enfiler(conn, "essai", "c")
    ordre = [prendre(conn, ["essai"], "w1", 60).id for _ in range(3)]
    assert ordre == [b, a, c]
    assert prendre(conn, ["essai"], "w1", 60) is None


def test_prendre_seulement_les_types_demandes(conn) -> None:
    enfiler(conn, "essai", "a")
    assert prendre(conn, ["autre"], "w1", 60) is None
    assert prendre(conn, [], "w1", 60) is None
    pris = prendre(conn, ["autre", "essai"], "w1", 60)
    assert pris is not None and pris.type == "essai"


def test_prise_marque_le_travail(conn) -> None:
    id_ = enfiler(conn, "essai", "a", donnees={"x": 1}, max_tentatives=4)
    pris = prendre(conn, ["essai"], "w1", 60)
    assert (pris.id, pris.cle, pris.donnees, pris.tentatives, pris.max_tentatives, pris.worker) \
        == (id_, "a", {"x": 1}, 1, 4, "w1")
    lg = ligne(conn, id_)
    assert lg["etat"] == "en_cours" and lg["pris"] is not None
    assert 59 <= (lg["echeance"] - lg["pris"]).total_seconds() <= 61


def test_skip_locked_ne_bloque_pas_et_saute_la_ligne_prise(base: str, conn) -> None:
    """Un travail en train d'être pris (transaction non validée) est sauté, sans attente."""
    premier = enfiler(conn, "essai", "a")
    second = enfiler(conn, "essai", "b")
    with psycopg.connect(base, row_factory=dict_row) as c1, \
            psycopg.connect(base, row_factory=dict_row) as c2:
        assert prendre(c1, ["essai"], "w1", 60).id == premier  # transaction encore ouverte
        c2.execute("SET lock_timeout = '1s'")  # sans SKIP LOCKED, c2 attendrait c1
        assert prendre(c2, ["essai"], "w2", 60).id == second
        c2.commit()
        c1.commit()


def test_prises_simultanees_jamais_en_double(base: str, conn) -> None:
    ids = {enfiler(conn, "essai", f"k{i}") for i in range(60)}
    pris: list[int] = []
    verrou = threading.Lock()
    depart = threading.Barrier(6)

    def worker(nom: str) -> None:
        with psycopg.connect(base, row_factory=dict_row, autocommit=True) as c:
            depart.wait()
            while (t := prendre(c, ["essai"], nom, 60)) is not None:
                with verrou:
                    pris.append(t.id)

    fils = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(6)]
    for f in fils:
        f.start()
    for f in fils:
        f.join(timeout=30)
    assert sorted(pris) == sorted(ids)  # chacun une fois, aucun oublié


def test_duree_limite_remet_en_file_et_ignore_le_premier_worker(conn) -> None:
    id_ = enfiler(conn, "essai", "a")
    premier = prendre(conn, ["essai"], "w1", 60)
    assert liberer_expires(conn) == []  # pas encore expiré
    expirer(conn, id_)
    liberes = liberer_expires(conn)
    assert [(lg["id"], lg["etat"], lg["worker"]) for lg in liberes] == [(id_, "en_attente", "w1")]
    assert "durée limite dépassée (worker w1)" in ligne(conn, id_)["derniere_erreur"]
    second = prendre(conn, ["essai"], "w2", 60)
    assert (second.id, second.tentatives) == (id_, 2)
    assert terminer(conn, premier, {"par": "w1"}) is False  # résultat en retard ignoré
    assert echouer(conn, premier, "trop tard", attente_s=0) is None
    assert terminer(conn, second, {"par": "w2"}) is True
    lg = ligne(conn, id_)
    assert (lg["etat"], lg["resultat"], lg["derniere_erreur"]) == ("fait", {"par": "w2"}, None)


def test_resultat_accepte_apres_echeance_si_personne_ne_l_a_repris(conn) -> None:
    id_ = enfiler(conn, "essai", "a")
    pris = prendre(conn, ["essai"], "w1", 60)
    expirer(conn, id_)
    liberer_expires(conn)
    assert terminer(conn, pris) is True
    assert ligne(conn, id_)["etat"] == "fait"
    assert prendre(conn, ["essai"], "w2", 60) is None


def test_duree_limite_apres_la_derniere_prise_donne_echec(conn) -> None:
    id_ = enfiler(conn, "essai", "a", max_tentatives=1)
    prendre(conn, ["essai"], "w1", 60)
    expirer(conn, id_)
    assert [lg["etat"] for lg in liberer_expires(conn)] == ["echec"]
    lg = ligne(conn, id_)
    assert lg["fini"] is not None and lg["echeance"] is None
    assert prendre(conn, ["essai"], "w2", 60) is None


def test_echec_reessaye_apres_attente_puis_definitif(conn) -> None:
    id_ = enfiler(conn, "essai", "a", max_tentatives=2)
    pris = prendre(conn, ["essai"], "w1", 60)
    assert echouer(conn, pris, "ValueError: bloc illisible", attente_s=3600) == "en_attente"
    assert ligne(conn, id_)["derniere_erreur"] == "ValueError: bloc illisible"
    assert prendre(conn, ["essai"], "w1", 60) is None  # pas avant la fin de l'attente
    conn.execute("UPDATE travaux SET disponible = now() WHERE id = %s", (id_,))
    pris = prendre(conn, ["essai"], "w1", 60)
    assert pris.tentatives == 2
    assert echouer(conn, pris, "encore", attente_s=0) == "echec"
    lg = ligne(conn, id_)
    assert (lg["etat"], lg["derniere_erreur"]) == ("echec", "encore")
    assert lg["fini"] is not None
    assert prendre(conn, ["essai"], "w1", 60) is None


def test_attente_apres_echec_double_puis_plafonne() -> None:
    assert [attente_apres_echec(n, base_s=30, plafond_s=600) for n in range(1, 7)] \
        == [30, 60, 120, 240, 480, 600]
    assert attente_apres_echec(0) == 30


def test_compter(conn) -> None:
    enfiler(conn, "essai", "a")
    enfiler(conn, "essai", "b")
    enfiler(conn, "autre", "a")
    prendre(conn, ["essai"], "w1", 60)
    assert compter(conn) == {("essai", "en_cours"): 1, ("essai", "en_attente"): 1,
                             ("autre", "en_attente"): 1}


def test_travaux_supprimes_avec_la_video(conn) -> None:
    video_id = conn.execute(
        "INSERT INTO videos (node, video, titre, mode, debut, segment_s, bloc_audio_s, variantes,"
        " audio, empreinte, recu) VALUES ('edge-a', 'v', 't', 'direct', now(), 6, 30,"
        " ARRAY['360p'], true, 'e', now()) RETURNING id"
    ).fetchone()["id"]
    enfiler(conn, "essai", "a", video_id=video_id)
    conn.execute("DELETE FROM videos WHERE id = %s", (video_id,))
    assert compter(conn) == {}

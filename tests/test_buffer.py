"""Buffer SQLite de l'Edge (S2-1) : index, pertes, vérification au redémarrage.

Les arrêts brutaux sont de vrais `kill -9` (SIGKILL) d'un sous-processus, au point exact demandé ;
puis l'Edge redémarre (vérification du buffer) et vide sa file vers le faux Cloud. Critère :
rien de perdu en silence, rien d'envoyé deux fois.
"""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from common.contrat import Descripteur
from common.ids import EventId
from edge.buffer import VERSION_SCHEMA, Buffer, priorite
from edge.envoyeur import ConfigEnvoyeur, Envoyeur
from tests.outils_envoi import NODE, VIDEO, FauxCloud, chemin, deposer, deposer_tout, faux_cloud

RACINE_DEPOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def cloud() -> Iterator[tuple[FauxCloud, str]]:
    with faux_cloud(FauxCloud(panne_tous_les=0)) as c:
        yield c


def descripteurs(dossier: Path) -> list[str]:
    return sorted(p.name for p in dossier.glob("*.json"))


# --- Index -----------------------------------------------------------------------------------


def test_priorite() -> None:
    def d(type_: str, numero: int | None = None, variante: str | None = None) -> Descripteur:
        return Descripteur(type=type_, cle=EventId(NODE, VIDEO, numero, variante).key(),
                           node=NODE, video=VIDEO, numero=numero, variante=variante,
                           fichier="x", octets=0, sha256="0" * 64,
                           produit="2026-12-14T09:01:48.412Z")
    elements = [d("segment", 0, "480p"), d("st", 1, "st"), d("segment", 1, "360p"),
                d("audio", 1, "opus"), d("st", 4, "st"), d("video"), d("segment", 0, "360p"),
                d("audio", 0, "opus"), d("fin", None, "fin")]
    assert [(x.type, x.numero, x.variante) for x in sorted(elements, key=priorite)] == [
        ("video", None, None), ("st", 4, "st"), ("st", 1, "st"),
        ("segment", 0, "360p"), ("segment", 1, "360p"), ("audio", 0, "opus"),
        ("audio", 1, "opus"), ("segment", 0, "480p"), ("fin", None, "fin"),
    ]


def test_reglages_de_durabilite(tmp_path: Path) -> None:
    b = Buffer(tmp_path)
    assert b._db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert b._db.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert b._db.execute("PRAGMA user_version").fetchone()[0] == VERSION_SCHEMA == 3


def test_inscription_une_seule_fois_et_ordre(tmp_path: Path) -> None:
    tous = deposer_tout(tmp_path, segments=2, blocs=2)
    b = Buffer(tmp_path)
    assert b.inscrire_nouveaux() == len(tous)
    assert b.inscrire_nouveaux() == 0
    assert Buffer(tmp_path).inscrire_nouveaux() == 0  # après réouverture aussi
    # Tant que la vidéo n'est pas confirmée, ses éléments attendent.
    assert b.prochains() == [tous[0].nom_fichier()]
    b.confirmer(tous[0].nom_fichier())
    assert [cle for cle in b.prochains()] == [
        d.nom_fichier() for d in sorted(tous[1:], key=priorite)]
    assert b.backlog() == (len(tous) - 1, sum(d.octets for d in tous[1:]))


def test_report_et_etat_persistant(tmp_path: Path) -> None:
    video = deposer(tmp_path, "video")
    b = Buffer(tmp_path)
    b.inscrire_nouveaux()
    b.reporter(video.nom_fichier(), "HTTP 503", delai_s=60)
    assert b.prochains() == []
    ligne = Buffer(tmp_path).ligne(video.nom_fichier())
    assert ligne["essais"] == 1 and ligne["derniere_erreur"] == "HTTP 503"


def test_pertes_par_raison_persistantes(tmp_path: Path) -> None:
    deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 0, "360p")
    b = Buffer(tmp_path)
    b.inscrire_nouveaux()
    b.perdre(seg.nom_fichier(), "refuse", "HTTP 409")
    assert b.pertes()["refuse"] == 1
    b.fermer()
    rouvert = Buffer(tmp_path)
    assert rouvert.pertes() == {"fichier_absent": 0, "empreinte": 0, "refuse": 1,
                                "descripteur_absent": 0, "descripteur_illisible": 0,
                                "descripteur_incomplet": 0, "original_absent": 0,
                                "rattrapage_echoue": 0}
    assert rouvert.ligne(seg.nom_fichier())["etat"] == "refuse"
    assert (tmp_path / "a-envoyer" / seg.nom_fichier()).exists()  # rien n'est jeté


@pytest.mark.parametrize("panne,raison", [
    ("fichier", "fichier_absent"),
    ("empreinte", "empreinte"),
    ("descripteur", "descripteur_absent"),
])
def test_verification_detecte_les_pertes(tmp_path: Path, panne: str, raison: str) -> None:
    deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 3, "480p")
    Buffer(tmp_path).inscrire_nouveaux()
    if panne == "fichier":
        (tmp_path / seg.fichier).unlink()
    elif panne == "empreinte":
        (tmp_path / seg.fichier).write_bytes(b"octets changes")
    else:
        (tmp_path / "a-envoyer" / seg.nom_fichier()).unlink()
    b = Buffer(tmp_path)
    assert b.verifier()["perdus"] == 1
    assert b.pertes()[raison] == 1
    assert b.ligne(seg.nom_fichier())["etat"] == "perdu"
    assert b.verifier()["perdus"] == 0  # pas compté deux fois


def test_tmp_complet_repris_tmp_incomplet_compte(tmp_path: Path) -> None:
    video = deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 0, "360p")
    a_envoyer = tmp_path / "a-envoyer"
    # Producteur tué avant le renommage : .tmp complet (seg) et .tmp tronqué (autre).
    (a_envoyer / seg.nom_fichier()).rename(a_envoyer / (seg.nom_fichier() + ".tmp"))
    autre = deposer(tmp_path, "segment", 1, "360p")
    contenu = (a_envoyer / autre.nom_fichier()).read_bytes()
    (a_envoyer / autre.nom_fichier()).unlink()
    (a_envoyer / (autre.nom_fichier() + ".tmp")).write_bytes(contenu[: len(contenu) // 2])
    b = Buffer(tmp_path)
    bilan = b.verifier()
    assert bilan["repris_tmp"] == 1 and bilan["incomplets_tmp"] == 1
    assert descripteurs(a_envoyer) == sorted([video.nom_fichier(), seg.nom_fichier()])
    assert list(a_envoyer.glob("*.tmp")) == []
    assert b.pertes()["descripteur_incomplet"] == 1


# --- Arrêts brutaux (kill -9) ----------------------------------------------------------------

# Sous-processus : prépare l'état, place un point d'arrêt (SIGKILL) puis lance l'envoyeur.
_SCRIPT = r"""
import os, signal, sys
from pathlib import Path

import common.fichiers
import edge.buffer as buffer
from edge.envoyeur import ConfigEnvoyeur, Envoyeur
from tests.outils_envoi import deposer, deposer_tout

racine, url, cas, simultanes = Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4])


def tuer(*args, **kwargs):
    os.kill(os.getpid(), signal.SIGKILL)


def apres(n, fonction):
    # Laisse passer n − 1 appels, tue au n-ième.
    appels = [0]
    def remplacant(*args, **kwargs):
        appels[0] += 1
        if appels[0] >= n:
            tuer()
        return fonction(*args, **kwargs)
    return remplacant


deposer_tout(racine, segments=3, blocs=2)
if cas == "avant_renommage":
    # Le producteur a écrit et forcé sur disque le .tmp du descripteur, pas encore renommé :
    # 1er renommage (fichier du segment) fait, tué au 2e (descripteur).
    common.fichiers.os.replace = apres(2, os.replace)
    deposer(racine, "segment", 3, "480p")
elif cas == "pendant_ecriture_tmp":
    # Le producteur est tué au milieu de l'écriture du .tmp.
    d = deposer(racine, "segment", 3, "480p")
    chemin = racine / "a-envoyer" / d.nom_fichier()
    contenu = chemin.read_bytes()
    chemin.unlink()
    with open(str(chemin) + ".tmp", "wb") as f:
        f.write(contenu[: len(contenu) // 2])
        f.flush()
        os.fsync(f.fileno())
    tuer()
elif cas == "entre_renommage_et_inscription":
    buffer.Buffer._inserer = apres(4, buffer.Buffer._inserer)
elif cas == "entre_confirmation_et_deplacement":
    buffer._deplacer = apres(3, buffer._deplacer)
elif cas == "reception_sans_confirmation":
    buffer.Buffer.confirmer = apres(3, buffer.Buffer.confirmer)
Envoyeur(ConfigEnvoyeur(racine=racine, cloud_url=url, envois_simultanes=simultanes,
                        essai_base_s=0, lien_base_s=0, alea=0)).passe()
sys.exit(3)  # jamais atteint si le point d'arrêt a joué
"""


def tuer_pendant(racine: Path, url: str, cas: str, simultanes: int = 1) -> None:
    """Un envoi à la fois par défaut : l'arrêt tombe exactement au point visé."""
    env = {**os.environ, "PYTHONPATH": str(RACINE_DEPOT)}
    commande = [sys.executable, "-c", _SCRIPT, str(racine), url, cas, str(simultanes)]
    fini = subprocess.run(commande, env=env, cwd=RACINE_DEPOT,  # noqa: S603 (script du test)
                          capture_output=True, timeout=60)
    assert fini.returncode == -signal.SIGKILL, fini.stderr.decode()


def etat_apres_arret(racine: Path, cas: str) -> None:
    """Vérifie que l'arrêt a bien eu lieu au point visé (sinon le test ne prouverait rien)."""
    a_envoyer = racine / "a-envoyer"
    base = racine / "buffer.sqlite3"
    db = sqlite3.connect(base) if base.exists() else None
    if cas == "avant_renommage":
        assert [p.name for p in a_envoyer.glob("*.tmp")] == [
            f"{NODE}__{VIDEO}__3__480p.json.tmp"]
        assert db is None  # l'envoyeur n'avait pas démarré
    elif cas == "entre_renommage_et_inscription":
        assert len(descripteurs(a_envoyer)) == 9
        assert db.execute("SELECT count(*) FROM elements").fetchone()[0] == 3
    elif cas == "entre_confirmation_et_deplacement":
        restes = [n for (n,) in db.execute(
            "SELECT descripteur FROM elements WHERE etat = 'confirme'")
            if (a_envoyer / n).exists()]
        assert len(restes) == 1  # confirmé en base, descripteur pas encore déplacé


def redemarrer_et_vider(racine: Path, url: str) -> Envoyeur:
    e = Envoyeur(ConfigEnvoyeur(racine=racine, cloud_url=url, essai_base_s=0, lien_base_s=0,
                                alea=0))
    for _ in range(20):
        if e.passe() == 0 and not e.a_envoyer():
            break
    return e


def verifier_zero_perte(racine: Path, etat: FauxCloud, e: Envoyeur) -> None:
    assert descripteurs(racine / "a-envoyer") == []
    assert list((racine / "a-envoyer").glob("*.tmp")) == []
    assert all(v == 0 for v in e.buffer.pertes().values()), e.buffer.pertes()
    assert e.buffer.etats() == {"confirme": len(descripteurs(racine / "envoye"))}
    for nom in descripteurs(racine / "envoye"):
        d = Descripteur.model_validate_json((racine / "envoye" / nom).read_bytes())
        assert etat.recus[chemin(d)] == (racine / d.fichier).read_bytes()


@pytest.mark.parametrize("cas,elements", [
    ("avant_renommage", 10),  # 9 + le segment dont le .tmp était complet
    ("entre_renommage_et_inscription", 9),
    ("entre_confirmation_et_deplacement", 9),
])
def test_arret_brutal_ni_perte_ni_double_envoi(
    tmp_path: Path, cloud: tuple[FauxCloud, str], cas: str, elements: int
) -> None:
    etat, url = cloud
    tuer_pendant(tmp_path, url, cas)
    etat_apres_arret(tmp_path, cas)
    e = redemarrer_et_vider(tmp_path, url)
    verifier_zero_perte(tmp_path, etat, e)
    assert len(descripteurs(tmp_path / "envoye")) == elements
    # Rien d'envoyé deux fois : une seule requête par clé.
    chemins = [p for p, _ in etat.journal]
    assert len(chemins) == len(set(chemins)) == elements
    assert {c for _, c in etat.journal} == {201}


def test_arret_pendant_ecriture_du_tmp(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    """Descripteur à moitié écrit : impossible à reprendre, mais compté (pas de perte muette)."""
    etat, url = cloud
    tuer_pendant(tmp_path, url, "pendant_ecriture_tmp")
    e = redemarrer_et_vider(tmp_path, url)
    assert e.buffer.pertes()["descripteur_incomplet"] == 1
    assert descripteurs(tmp_path / "a-envoyer") == []
    assert len(etat.recus) == 9


def test_arret_apres_reception_avant_confirmation(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    """Le Cloud a reçu, l'Edge meurt avant d'enregistrer la confirmation : un rejeu, reçu 200.

    Le PUT part deux fois, mais le Cloud ne le reçoit qu'une fois (idempotence, D3).
    """
    etat, url = cloud
    tuer_pendant(tmp_path, url, "reception_sans_confirmation")
    e = redemarrer_et_vider(tmp_path, url)
    verifier_zero_perte(tmp_path, etat, e)
    rejoues = [p for p in {p for p, _ in etat.journal} if etat.codes(p) == [201, 200]]
    assert len(rejoues) == 1
    assert all(etat.codes(p) == [201] for p, _ in etat.journal if p not in rejoues)


def test_base_lisible_apres_arret_brutal(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    _, url = cloud
    tuer_pendant(tmp_path, url, "entre_renommage_et_inscription")
    db = sqlite3.connect(tmp_path / "buffer.sqlite3")
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert db.execute("SELECT count(*) FROM elements").fetchone()[0] == 3


def test_arret_brutal_avec_envois_simultanes(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    """Avec 2 envois simultanés, un arrêt brutal peut tomber pendant qu'un autre envoi est reçu
    mais pas encore enregistré : au plus 2 rejeux (un par fil d'envoi), chacun reçu une seule
    fois par le Cloud (réponse 200). Aucune perte."""
    etat, url = cloud
    tuer_pendant(tmp_path, url, "reception_sans_confirmation", simultanes=2)
    e = redemarrer_et_vider(tmp_path, url)
    verifier_zero_perte(tmp_path, etat, e)
    chemins = {p for p, _ in etat.journal}
    rejoues = [p for p in chemins if etat.codes(p) == [201, 200]]
    assert 1 <= len(rejoues) <= 2
    assert all(etat.codes(p) == [201] for p in chemins - set(rejoues))


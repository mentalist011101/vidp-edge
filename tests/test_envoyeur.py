"""Envoyeur (S1-5) contre un faux Cloud (docs/INTERFACES.md, section 7).

Le faux Cloud répond 201 au premier PUT d'une clé, 200 « déjà reçu » au rejeu, 503 une fois sur
trois, et 404 à un élément dont la vidéo n'est pas encore reçue. Critère du contrat : tout finit
dans envoye/ et rien n'est renvoyé après confirmation.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from common.contrat import Descripteur, SousTitres, VideoMeta
from common.fichiers import ecrire_atomique, ecrire_json, sha256
from common.ids import EventId
from edge.envoyeur import ConfigEnvoyeur, Envoyeur, rang

NODE, VIDEO = "edge-a", "cam1-20261214-090000"


# --- Faux Cloud -----------------------------------------------------------------------------


@dataclass
class FauxCloud:
    """État du faux Cloud : clés reçues, journal des requêtes, réponses imposées."""

    panne_tous_les: int = 3  # 503 une requête sur N (0 : jamais)
    imposes: dict[str, int] = field(default_factory=dict)  # chemin → code forcé
    recus: dict[str, bytes] = field(default_factory=dict)  # chemin → corps reçu
    journal: list[tuple[str, int]] = field(default_factory=list)  # (chemin, code)
    entetes: dict[str, dict[str, str]] = field(default_factory=dict)
    compteur: int = 0
    verrou: threading.Lock = field(default_factory=threading.Lock)

    def repondre(self, chemin: str, corps: bytes, entetes: dict[str, str]) -> int:
        with self.verrou:
            self.compteur += 1
            if chemin in self.imposes:
                code = self.imposes[chemin]
            elif self.panne_tous_les and self.compteur % self.panne_tous_les == 0:
                code = 503
            elif not chemin.startswith("/api/v1/videos/") and _video_de(chemin) not in self.recus:
                code = 404
            elif chemin in self.recus:
                code = 200 if self.recus[chemin] == corps else 409
            else:
                self.recus[chemin] = corps
                self.entetes[chemin] = entetes
                code = 201
            self.journal.append((chemin, code))
            return code

    def codes(self, chemin: str) -> list[int]:
        return [c for p, c in self.journal if p == chemin]


def _video_de(chemin: str) -> str:
    _, _, _, _, node, video, *_ = chemin.split("/")
    return f"/api/v1/videos/{node}/{video}"


@pytest.fixture
def cloud() -> Iterator[tuple[FauxCloud, str]]:
    etat = FauxCloud()

    class Gestionnaire(BaseHTTPRequestHandler):
        def do_PUT(self) -> None:  # noqa: N802 (nom imposé par http.server)
            corps = self.rfile.read(int(self.headers["Content-Length"]))
            code = etat.repondre(self.path, corps, dict(self.headers))
            reponse = json.dumps({"cle": self.path, "statut": {201: "cree", 200: "deja_recu"}
                                  .get(code, "erreur")}).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(reponse)))
            self.end_headers()
            self.wfile.write(reponse)

        def log_message(self, *args: object) -> None:
            pass

    serveur = ThreadingHTTPServer(("127.0.0.1", 0), Gestionnaire)
    fil = threading.Thread(target=serveur.serve_forever, args=(0.05,), daemon=True)
    fil.start()
    yield etat, f"http://127.0.0.1:{serveur.server_address[1]}"
    serveur.shutdown()
    serveur.server_close()


# --- Buffer factice -------------------------------------------------------------------------


def deposer(racine: Path, type_: str, numero: int | None = None,
            variante: str | None = None, contenu: bytes | None = None) -> Descripteur:
    """Écrit un fichier factice et son descripteur dans a-envoyer/, comme B2 ou B3."""
    dossier = Path("videos") / VIDEO
    if type_ == "video":
        fichier = dossier / "video.json"
        contenu = VideoMeta(node=NODE, video=VIDEO, titre="Caméra 1", mode="direct",
                            debut="2026-12-14T09:00:00.000Z", audio=True
                            ).model_dump_json(by_alias=True).encode()
    elif type_ == "st":
        fichier = dossier / "st" / f"blk_{numero:06d}.json"
        contenu = SousTitres(node=NODE, video=VIDEO, bloc=numero, reprise=0, debut_s=30.0 * numero,
                             duree_s=30.0, version="brouillon", modele="small", voix=False,
                             langue=None, segments=[], produit="2026-12-14T09:02:13.880Z",
                             calcul_s=1.0).model_dump_json(by_alias=True).encode()
    else:
        fichier = dossier / variante / f"seg_{numero:06d}.ts"
        contenu = contenu or f"{variante}-{numero}".encode()
    ecrire_atomique(racine / fichier, contenu)
    d = Descripteur(
        type=type_, cle=EventId(NODE, VIDEO, numero, variante).key(), node=NODE, video=VIDEO,
        numero=numero, variante=variante,
        reprise=None if type_ == "video" else 0, fichier=fichier.as_posix(),
        octets=len(contenu), sha256=sha256(racine / fichier),
        debut_s=None if type_ == "video" else 6.0 * numero,
        duree_s=None if type_ == "video" else 6.0, produit="2026-12-14T09:01:48.412Z",
    )
    ecrire_json(racine / "a-envoyer" / d.nom_fichier(), d)
    return d


def deposer_tout(racine: Path, segments: int = 4, blocs: int = 2) -> list[Descripteur]:
    tous = [deposer(racine, "video")]
    tous += [deposer(racine, "st", n, "st") for n in range(blocs)]
    for variante in ("360p", "480p"):
        tous += [deposer(racine, "segment", n, variante) for n in range(segments)]
    return tous


def envoyeur(racine: Path, url: str, **kw: float) -> Envoyeur:
    kw.setdefault("delai_requete_s", 2.0)
    return Envoyeur(ConfigEnvoyeur(racine=racine, cloud_url=url,
                                   delai_nouvel_essai_s=kw.pop("delai", 0.0), **kw))


def vider(e: Envoyeur, passes: int = 50) -> None:
    for _ in range(passes):
        e.passe()
        if not e.a_envoyer():
            return


def _chemin(d: Descripteur) -> str:
    if d.type == "video":
        return f"/api/v1/videos/{NODE}/{VIDEO}"
    if d.type == "st":
        return f"/api/v1/sous-titres/{NODE}/{VIDEO}/{d.numero}"
    return f"/api/v1/segments/{NODE}/{VIDEO}/{d.variante}/{d.numero}"


# --- Tests ----------------------------------------------------------------------------------


def test_tout_finit_dans_envoye_sans_renvoi_apres_confirmation(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    etat, url = cloud
    tous = deposer_tout(tmp_path)
    vider(envoyeur(tmp_path, url))

    assert list((tmp_path / "a-envoyer").iterdir()) == []
    assert sorted(p.name for p in (tmp_path / "envoye").iterdir()) == sorted(
        d.nom_fichier() for d in tous)
    assert 503 in [c for _, c in etat.journal], "le faux Cloud doit avoir répondu 503"
    for d in tous:
        codes = etat.codes(_chemin(d))
        assert codes.count(201) == 1
        # Plus aucune requête après la confirmation.
        assert codes[-1] in (200, 201) and sum(c in (200, 201) for c in codes) == 1
        assert etat.recus[_chemin(d)] == (tmp_path / d.fichier).read_bytes()


def test_ordre_video_sous_titres_360p_480p(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer_tout(tmp_path, segments=3, blocs=3)
    envoyeur(tmp_path, url).passe()
    ordre = [p for p, _ in etat.journal]
    assert ordre == [
        f"/api/v1/videos/{NODE}/{VIDEO}",
        *(f"/api/v1/sous-titres/{NODE}/{VIDEO}/{n}" for n in (2, 1, 0)),  # récents d'abord
        *(f"/api/v1/segments/{NODE}/{VIDEO}/360p/{n}" for n in range(3)),
        *(f"/api/v1/segments/{NODE}/{VIDEO}/480p/{n}" for n in range(3)),
    ]
    assert 404 not in [c for _, c in etat.journal]


def test_elements_attendent_la_video(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    deposer(tmp_path, "segment", 0, "360p")
    etat.imposes[_chemin(video)] = 503
    e = envoyeur(tmp_path, url)
    for _ in range(3):
        e.passe()
    # Aucun segment tenté tant que la vidéo n'est pas confirmée : pas de 404 inutile.
    assert {p for p, _ in etat.journal} == {_chemin(video)}
    del etat.imposes[_chemin(video)]
    vider(e)
    assert list((tmp_path / "a-envoyer").iterdir()) == []


def test_rejeu_apres_confirmation_perdue(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    """Le Cloud a reçu l'élément mais la confirmation s'est perdue : 200 au rejeu, confirmé."""
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    etat.recus[_chemin(video)] = (tmp_path / video.fichier).read_bytes()
    assert envoyeur(tmp_path, url).passe() == 1
    assert etat.codes(_chemin(video)) == [200]
    assert (tmp_path / "envoye" / video.nom_fichier()).exists()


@pytest.mark.parametrize("code", [409, 422])
def test_refus_journalise_sans_nouvel_essai(
    tmp_path: Path, cloud: tuple[FauxCloud, str], code: int, caplog: pytest.LogCaptureFixture
) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 0, "480p")
    etat.imposes[_chemin(seg)] = code
    e = envoyeur(tmp_path, url)
    for _ in range(5):
        e.passe()
    assert etat.codes(_chemin(seg)) == [code]
    assert (tmp_path / "a-envoyer" / seg.nom_fichier()).exists()  # rien n'est jeté (D4)
    refus = [r for r in caplog.records if r.levelname == "ERROR"]
    assert refus and refus[0].event == seg.cle and refus[0].http == code


def test_cloud_injoignable_puis_revenu(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    tous = deposer_tout(tmp_path, segments=2, blocs=1)
    # Port fermé : connexion refusée, rien ne bouge, pas d'exception.
    hors_ligne = envoyeur(tmp_path, "http://127.0.0.1:9", delai_requete_s=0.5)
    assert hors_ligne.passe() == 0
    assert len(list((tmp_path / "a-envoyer").iterdir())) == len(tous)
    vider(envoyeur(tmp_path, url))
    assert len(list((tmp_path / "envoye").iterdir())) == len(tous)


def test_delai_avant_nouvel_essai(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    etat.imposes[_chemin(video)] = 503
    e = envoyeur(tmp_path, url, delai=60)
    e.passe()
    e.passe()
    assert etat.codes(_chemin(video)) == [503]


def test_entetes_et_corps_du_segment(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    deposer(tmp_path, "video")
    seg = deposer(tmp_path, "segment", 17, "480p", contenu=b"\x47" * 188 * 10)
    vider(envoyeur(tmp_path, url))
    entetes = etat.entetes[_chemin(seg)]
    assert entetes["Content-Type"] == "video/mp2t"
    assert entetes["X-VidP-Sha256"] == seg.sha256
    assert float(entetes["X-VidP-Duree-S"]) == 6.0
    assert float(entetes["X-VidP-Debut-S"]) == 102.0
    assert entetes["X-VidP-Reprise"] == "0"
    assert entetes["X-VidP-Produit"] == seg.produit
    assert etat.recus[_chemin(seg)] == b"\x47" * 188 * 10


def test_ignore_tmp_et_descripteur_illisible(
    tmp_path: Path, cloud: tuple[FauxCloud, str]
) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    e = envoyeur(tmp_path, url)
    (tmp_path / "a-envoyer" / "x.json.tmp").write_text("{}")
    (tmp_path / "a-envoyer" / "casse.json").write_text("{pas du json")
    assert e.a_envoyer() == []
    assert e.passe() == 0
    assert etat.journal == []


def test_fichier_absent_non_reessaye(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    etat, url = cloud
    etat.panne_tous_les = 0
    video = deposer(tmp_path, "video")
    (tmp_path / video.fichier).unlink()
    e = envoyeur(tmp_path, url)
    e.passe()
    e.passe()
    assert etat.journal == []
    assert (tmp_path / "a-envoyer" / video.nom_fichier()).exists()


def test_rang() -> None:
    def d(type_: str, numero: int | None = None, variante: str | None = None) -> Descripteur:
        return Descripteur(type=type_, cle=EventId(NODE, VIDEO, numero, variante).key(),
                           node=NODE, video=VIDEO, numero=numero, variante=variante,
                           fichier="x", octets=0, sha256="0" * 64,
                           produit="2026-12-14T09:01:48.412Z")
    elements = [d("segment", 0, "480p"), d("st", 1, "st"), d("segment", 1, "360p"),
                d("st", 4, "st"), d("video"), d("segment", 0, "360p")]
    assert [(x.type, x.numero, x.variante) for x in sorted(elements, key=rang)] == [
        ("video", None, None), ("st", 4, "st"), ("st", 1, "st"),
        ("segment", 0, "360p"), ("segment", 1, "360p"), ("segment", 0, "480p"),
    ]


def test_boucle_s_arrete(tmp_path: Path, cloud: tuple[FauxCloud, str]) -> None:
    _, url = cloud
    deposer_tout(tmp_path, segments=1, blocs=1)
    arret = threading.Event()
    fil = threading.Thread(target=envoyeur(tmp_path, url, scrutation_s=0.05).executer,
                           args=(arret,))
    fil.start()
    try:
        for _ in range(100):
            if not list((tmp_path / "a-envoyer").iterdir()):
                break
            arret.wait(0.05)
        assert list((tmp_path / "a-envoyer").iterdir()) == []
    finally:
        arret.set()
        fil.join(timeout=5)
    assert not fil.is_alive()

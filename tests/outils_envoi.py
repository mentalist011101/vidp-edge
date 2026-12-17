"""Outils de test de l'envoi : faux Cloud du contrat et buffer factice.

Faux Cloud (docs/INTERFACES.md, section 7) : 201 au premier PUT d'une clé, 200 « déjà reçu » au
rejeu (409 si le corps diffère), 503 une fois sur trois, 404 à un élément dont la vidéo n'est pas
encore reçue. Partagé par tests/test_envoyeur.py, tests/test_buffer.py et les tests de panne.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from common.contrat import Descripteur, SousTitres, VideoMeta
from common.fichiers import ecrire_atomique, ecrire_json, sha256
from common.ids import EventId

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


@contextmanager
def faux_cloud(etat: FauxCloud | None = None, hote: str = "127.0.0.1",
               port: int = 0) -> Iterator[tuple[FauxCloud, str]]:
    """Lance le faux Cloud dans un fil ; donne son état et son adresse."""
    etat = etat or FauxCloud()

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

    serveur = ThreadingHTTPServer((hote, port), Gestionnaire)
    fil = threading.Thread(target=serveur.serve_forever, args=(0.05,), daemon=True)
    fil.start()
    try:
        yield etat, f"http://{hote}:{serveur.server_address[1]}"
    finally:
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


def chemin(d: Descripteur) -> str:
    if d.type == "video":
        return f"/api/v1/videos/{NODE}/{VIDEO}"
    if d.type == "st":
        return f"/api/v1/sous-titres/{NODE}/{VIDEO}/{d.numero}"
    return f"/api/v1/segments/{NODE}/{VIDEO}/{d.variante}/{d.numero}"

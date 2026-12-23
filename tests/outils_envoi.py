"""Outils de test de l'envoi : faux Cloud du contrat et buffer factice.

Faux Cloud (docs/INTERFACES.md, section 7) : 201 au premier PUT d'une clé, 200 « déjà reçu » au
rejeu (409 si le corps diffère), 503 une fois sur trois, 404 à un élément dont la vidéo n'est pas
encore reçue. Partagé par tests/test_envoyeur.py, tests/test_buffer.py et les tests de panne.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import threading
import time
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
    latence_s: float = 0.0  # temps de traitement simulé de chaque requête
    # Chemins reçus et enregistrés, mais dont la réponse est perdue (connexion coupée), une fois.
    perdre_reponse: set[str] = field(default_factory=set)
    tout_fermer: bool = False  # chaque requête : connexion coupée sans traitement ni réponse
    en_cours: int = 0
    max_simultanes: int = 0  # plus grand nombre de requêtes traitées en même temps
    verrou: threading.Lock = field(default_factory=threading.Lock)

    def refuser_connexion(self, chemin: str) -> bool:
        """Vrai si la requête n'est pas traitée (lien coupé) : code 0 dans le journal."""
        with self.verrou:
            if self.tout_fermer:
                self.journal.append((chemin, 0))
            return self.tout_fermer

    def taire_reponse(self, chemin: str) -> bool:
        """Vrai (une fois par chemin) si la réponse doit être perdue après traitement."""
        with self.verrou:
            if chemin in self.perdre_reponse:
                self.perdre_reponse.discard(chemin)
                return True
            return False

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


def serveur_http(etat: FauxCloud, hote: str = "127.0.0.1", port: int = 0) -> ThreadingHTTPServer:
    """Serveur HTTP du faux Cloud. GET /__etat : journal et empreintes reçues, en JSON."""

    class Gestionnaire(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # connexions gardées ouvertes, comme un vrai serveur

        def do_PUT(self) -> None:  # noqa: N802 (nom imposé par http.server)
            attendu = int(self.headers["Content-Length"])
            corps = self.rfile.read(attendu)
            if len(corps) < attendu:  # connexion perdue en cours d'envoi : rien n'est enregistré
                self.close_connection = True
                return
            with etat.verrou:
                etat.en_cours += 1
                etat.max_simultanes = max(etat.max_simultanes, etat.en_cours)
            try:
                if etat.latence_s:
                    time.sleep(etat.latence_s)
                if etat.refuser_connexion(self.path):
                    self.close_connection = True  # fermée sans traitement ni réponse
                    return
                code = etat.repondre(self.path, corps, dict(self.headers))
                if etat.taire_reponse(self.path):
                    self.close_connection = True  # reçu, mais la confirmation se perd
                    return
            finally:
                with etat.verrou:
                    etat.en_cours -= 1
            self._json(code, {"cle": self.path, "statut": {201: "cree", 200: "deja_recu"}
                              .get(code, "erreur")})

        def do_GET(self) -> None:  # noqa: N802
            if self.path != "/__etat":
                self._json(404, {"erreur": "inconnu"})
                return
            with etat.verrou:
                self._json(200, {"journal": etat.journal, "en_cours": etat.en_cours,
                                 "recus": {p: hashlib.sha256(c).hexdigest()
                                           for p, c in etat.recus.items()}})

        def _json(self, code: int, donnees: object) -> None:
            reponse = json.dumps(donnees).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(reponse)))
            self.end_headers()
            self.wfile.write(reponse)

        def log_message(self, *args: object) -> None:
            pass

    return ThreadingHTTPServer((hote, port), Gestionnaire)


@contextmanager
def faux_cloud(etat: FauxCloud | None = None, hote: str = "127.0.0.1",
               port: int = 0, tls: ssl.SSLContext | None = None
               ) -> Iterator[tuple[FauxCloud, str]]:
    """Lance le faux Cloud dans un fil ; donne son état et son adresse (https avec `tls`)."""
    etat = etat or FauxCloud()
    serveur = serveur_http(etat, hote, port)
    if tls is not None:  # mTLS (S5-1) : la poignée de main se fait à chaque connexion acceptée
        serveur.socket = tls.wrap_socket(serveur.socket, server_side=True)
    fil = threading.Thread(target=serveur.serve_forever, args=(0.05,), daemon=True)
    fil.start()
    try:
        schema = "https" if tls is not None else "http"
        yield etat, f"{schema}://{hote}:{serveur.server_address[1]}"
    finally:
        serveur.shutdown()
        serveur.server_close()


# --- Buffer factice -------------------------------------------------------------------------


def deposer(racine: Path, type_: str, numero: int | None = None,
            variante: str | None = None, contenu: bytes | None = None,
            produit: str = "2026-12-14T09:01:48.412Z") -> Descripteur:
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
    elif type_ == "fin":  # vidéo terminée (#169), corps du PUT …/fin
        fichier = dossier / "fin.json"
        contenu = json.dumps({"dernier_segment": 3, "fin": produit}).encode()
        variante = "fin"
    elif type_ == "audio":  # bloc audio en Opus (#116), 30 s
        fichier = dossier / "audio" / f"blk_{numero:06d}.opus"
        contenu = contenu or f"opus-{numero}".encode()
    else:
        fichier = dossier / variante / f"seg_{numero:06d}.ts"
        contenu = contenu or f"{variante}-{numero}".encode()
    ecrire_atomique(racine / fichier, contenu)
    sans_position = type_ in ("video", "fin")
    d = Descripteur(
        type=type_, cle=EventId(NODE, VIDEO, numero, variante).key(), node=NODE, video=VIDEO,
        numero=numero, variante=variante,
        reprise=None if sans_position else 0, fichier=fichier.as_posix(),
        octets=len(contenu), sha256=sha256(racine / fichier),
        debut_s=None if sans_position else (30.0 if type_ == "audio" else 6.0) * numero,
        duree_s=None if sans_position else 30.0 if type_ == "audio" else 6.0,
        produit=produit,
    )
    ecrire_json(racine / "a-envoyer" / d.nom_fichier(), d)
    return d


def deposer_original(racine: Path, numero: int, debut_s: float, duree_s: float = 6.0,
                     contenu: bytes | None = None) -> Descripteur:
    """Morceau d'original factice et son descripteur dans originaux/, comme B2 (S2-3)."""
    fichier = Path("videos") / VIDEO / "original" / f"orig_{numero:06d}.ts"
    contenu = contenu or f"original-{numero}".encode()
    ecrire_atomique(racine / fichier, contenu)
    d = Descripteur(
        type="original", cle=EventId(NODE, VIDEO, numero, "original").key(), node=NODE,
        video=VIDEO, numero=numero, variante="original", reprise=0, fichier=fichier.as_posix(),
        octets=len(contenu), sha256=sha256(racine / fichier), debut_s=debut_s, duree_s=duree_s,
        produit="2026-12-14T09:01:48.412Z",
    )
    ecrire_json(racine / "originaux" / d.nom_fichier(), d)
    return d


def deposer_tout(racine: Path, segments: int = 4, blocs: int = 2) -> list[Descripteur]:
    tous = [deposer(racine, "video")]
    tous += [deposer(racine, "st", n, "st") for n in range(blocs)]
    for variante in ("360p", "480p"):
        tous += [deposer(racine, "segment", n, variante) for n in range(segments)]
    return tous


def chemin(d: Descripteur) -> str:
    if d.type == "fin":
        return f"/api/v1/videos/{NODE}/{VIDEO}/fin"
    if d.type == "video":
        return f"/api/v1/videos/{NODE}/{VIDEO}"
    if d.type == "st":
        return f"/api/v1/sous-titres/{NODE}/{VIDEO}/{d.numero}"
    if d.type == "audio":
        return f"/api/v1/audio/{NODE}/{VIDEO}/{d.numero}"
    return f"/api/v1/segments/{NODE}/{VIDEO}/{d.variante}/{d.numero}"


def main() -> None:
    """Faux Cloud seul, pour un espace de noms réseau : python -m tests.outils_envoi --hote …"""
    arguments = argparse.ArgumentParser(description=main.__doc__)
    arguments.add_argument("--hote", default="127.0.0.1")
    arguments.add_argument("--port", type=int, default=8000)
    arguments.add_argument("--panne-tous-les", type=int, default=3)
    arguments.add_argument("--latence-s", type=float, default=0.0)
    a = arguments.parse_args()
    etat = FauxCloud(panne_tous_les=a.panne_tous_les, latence_s=a.latence_s)
    serveur_http(etat, a.hote, a.port).serve_forever()


if __name__ == "__main__":
    main()

"""Envoyeur de l'Edge (B4, tâche S1-5) : envoyer au Cloud tout élément prêt, jusqu'à confirmation.

Entrée : les descripteurs de a-envoyer/ (docs/INTERFACES.md, section 5), déposés par le
découpeur (vidéo, segments) et le transcripteur (sous-titres).
Sortie : des PUT adressés par la clé vers l'API de réception du Cloud (F4, section 7).

Règles du contrat :
- ordre d'envoi : vidéo, puis sous-titres (les plus récents d'abord, D4), puis 360p, puis 480p
  (D1) ; les éléments d'une vidéo attendent que sa vidéo soit confirmée (sinon 404) ;
- 200 ou 201 : confirmé, le descripteur est déplacé dans envoye/ (D3 : sortie du buffer après
  confirmation seulement) ;
- 409 ou 422 : erreur journalisée, pas de nouvel essai ;
- tout le reste (404, 5xx, délai dépassé, Cloud injoignable) : nouvel essai plus tard.

Le PUT est idempotent : si la confirmation se perd (coupure après la réception), le même PUT
rejoué reçoit 200 « déjà reçu » et le descripteur part dans envoye/. Rien n'est perdu.

Tranche minimale : délai fixe entre deux essais, un envoi à la fois, une connexion neuve par
requête. Backoff exponentiel, envois simultanés et partage du débit viennent en S2-2 ; l'état
« rejeté » (409, 422) n'est gardé qu'en mémoire jusqu'au buffer SQLite (S2-1).
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from pydantic import ValidationError

from common.contrat import Descripteur

log = logging.getLogger("edge.envoyeur")

A_ENVOYER = "a-envoyer"
ENVOYE = "envoye"
CONFIRME = frozenset({200, 201})
REFUSE = frozenset({409, 422})  # le Cloud ne changera pas d'avis : ne pas réessayer
_RANG = {"video": 0, "st": 1, "360p": 2, "480p": 3}


@dataclass(frozen=True)
class ConfigEnvoyeur:
    racine: Path  # EDGE_BUFFER_DIR
    cloud_url: str  # EDGE_CLOUD_URL, ex. http://cloud:8000
    delai_requete_s: float = 10.0  # délai d'attente d'une opération réseau
    delai_nouvel_essai_s: float = 2.0  # attente avant de réessayer un élément non confirmé
    scrutation_s: float = 0.5  # attente quand il n'y a rien à envoyer

    def __post_init__(self) -> None:
        if urlsplit(self.cloud_url).scheme not in ("http", "https"):
            raise ValueError(f"cloud_url invalide : {self.cloud_url!r}")


@dataclass(frozen=True)
class Requete:
    chemin: str
    corps: bytes
    entetes: dict[str, str]


def rang(d: Descripteur) -> tuple[int, str, int]:
    """Clé de tri : vidéo, sous-titres (récents d'abord), 360p, 480p ; par vidéo puis numéro."""
    if d.type == "video":
        return (_RANG["video"], d.video, 0)
    numero = d.numero or 0
    if d.type == "st":
        return (_RANG["st"], d.video, -numero)
    return (_RANG[d.variante], d.video, numero)


def requete(d: Descripteur, racine: Path) -> Requete:
    """Construit le PUT de F4 pour un descripteur ; lit le fichier désigné."""
    corps = (racine / d.fichier).read_bytes()
    node, video = quote(d.node), quote(d.video)
    if d.type == "video":
        return Requete(f"/api/v1/videos/{node}/{video}", corps,
                       {"Content-Type": "application/json"})
    if d.type == "st":
        return Requete(f"/api/v1/sous-titres/{node}/{video}/{d.numero}", corps,
                       {"Content-Type": "application/json"})
    if d.type == "segment" and d.variante in ("360p", "480p"):
        return Requete(f"/api/v1/segments/{node}/{video}/{d.variante}/{d.numero}", corps, {
            "Content-Type": "video/mp2t",
            "X-VidP-Sha256": d.sha256,
            "X-VidP-Duree-S": str(d.duree_s),
            "X-VidP-Debut-S": str(d.debut_s),
            "X-VidP-Reprise": str(d.reprise),
            "X-VidP-Produit": d.produit,
        })
    raise ValueError(f"élément non envoyable : type {d.type!r}, variante {d.variante!r}")


class CloudInjoignable(Exception):
    """Erreur réseau : connexion refusée, délai dépassé, réponse coupée."""


class Envoyeur:
    """Parcourt a-envoyer/ et envoie chaque élément au Cloud jusqu'à sa confirmation."""

    def __init__(self, cfg: ConfigEnvoyeur) -> None:
        self.cfg = cfg
        url = urlsplit(cfg.cloud_url)
        self._https = url.scheme == "https"
        self._hote = url.hostname or ""
        self._port = url.port
        self._prefixe = url.path.rstrip("/")
        self._prochain_essai: dict[str, float] = {}  # nom du descripteur → instant (monotonic)
        self._rejetes: set[str] = set()  # descripteurs refusés ou illisibles : plus d'essai
        for nom in (A_ENVOYER, ENVOYE):
            (cfg.racine / nom).mkdir(parents=True, exist_ok=True)

    # Lecture de la file

    def _lire(self, chemin: Path) -> Descripteur | None:
        try:
            return Descripteur.model_validate_json(chemin.read_bytes())
        except FileNotFoundError:
            return None  # déplacé entre le listage et la lecture
        except (ValidationError, ValueError) as e:
            self._rejetes.add(chemin.name)
            log.error("descripteur illisible, ignoré", extra={"fichier": chemin.name,
                                                               "erreur": str(e)})
            return None

    def a_envoyer(self) -> list[Descripteur]:
        """Descripteurs à envoyer maintenant, dans l'ordre d'envoi."""
        maintenant = time.monotonic()
        prets = []
        for chemin in (self.cfg.racine / A_ENVOYER).glob("*.json"):  # *.json.tmp exclus
            if chemin.name in self._rejetes:
                continue
            d = self._lire(chemin)
            if d is not None:
                prets.append(d)
        # Une vidéo pas encore confirmée bloque ses éléments : ils recevraient 404.
        videos_en_attente = {d.video for d in prets
                             if d.type == "video" and d.nom_fichier() not in self._rejetes}
        return sorted(
            (d for d in prets
             if self._prochain_essai.get(d.nom_fichier(), 0.0) <= maintenant
             and (d.type == "video" or d.video not in videos_en_attente)),
            key=rang,
        )

    # Envoi

    def _put(self, r: Requete) -> tuple[int, bytes]:
        classe = http.client.HTTPSConnection if self._https else http.client.HTTPConnection
        connexion = classe(self._hote, self._port, timeout=self.cfg.delai_requete_s)
        try:
            connexion.request("PUT", self._prefixe + r.chemin, body=r.corps, headers=r.entetes)
            reponse = connexion.getresponse()
            return reponse.status, reponse.read()
        except (OSError, http.client.HTTPException) as e:  # TimeoutError est un OSError
            raise CloudInjoignable(f"{type(e).__name__}: {e}") from e
        finally:
            connexion.close()

    def envoyer(self, d: Descripteur) -> bool:
        """Envoie un élément ; renvoie True s'il est confirmé (et déplacé dans envoye/).

        Lève CloudInjoignable si le Cloud ne répond pas : inutile d'essayer les suivants.
        """
        nom = d.nom_fichier()
        champs = d.event_id().log_fields()
        try:
            r = requete(d, self.cfg.racine)
        except (OSError, ValueError) as e:
            # Fichier absent ou illisible : réessayer n'y changera rien. Les pertes seront
            # comptées par la vérification du buffer (S2-1).
            self._rejetes.add(nom)
            log.error("élément non envoyable", extra={**champs, "erreur": str(e)})
            return False
        debut = time.monotonic()
        try:
            code, corps = self._put(r)
        except CloudInjoignable as e:
            self._prochain_essai[nom] = time.monotonic() + self.cfg.delai_nouvel_essai_s
            log.warning("cloud injoignable, nouvel essai plus tard",
                        extra={**champs, "erreur": str(e)})
            raise
        duree_ms = round((time.monotonic() - debut) * 1000, 1)
        details = {**champs, "http": code, "octets": len(r.corps), "duree_ms": duree_ms}
        if code in CONFIRME:
            os.replace(self.cfg.racine / A_ENVOYER / nom, self.cfg.racine / ENVOYE / nom)
            self._prochain_essai.pop(nom, None)
            log.info("élément confirmé", extra={**details, "statut": _statut(corps)})
            return True
        if code in REFUSE:
            self._rejetes.add(nom)
            log.error("élément refusé par le cloud, pas de nouvel essai",
                      extra={**details, "reponse": corps[:500].decode(errors="replace")})
            return False
        self._prochain_essai[nom] = time.monotonic() + self.cfg.delai_nouvel_essai_s
        log.warning("élément non confirmé, nouvel essai plus tard",
                    extra={**details, "reponse": corps[:500].decode(errors="replace")})
        return False

    def passe(self) -> int:
        """Un parcours de a-envoyer/ ; renvoie le nombre d'éléments confirmés."""
        confirmes = 0
        relister = True
        while relister:
            relister = False
            for d in self.a_envoyer():
                try:
                    ok = self.envoyer(d)
                except CloudInjoignable:
                    return confirmes
                confirmes += ok
                if ok and d.type == "video":
                    relister = True  # ses éléments ne sont plus bloqués : les prendre tout de suite
                    break
        return confirmes

    def executer(self, arret: threading.Event) -> None:
        """Boucle du fil d'exécution de l'envoyeur, jusqu'à ce que `arret` soit levé."""
        log.info("envoyeur démarré", extra={"cloud_url": self.cfg.cloud_url})
        while not arret.is_set():
            if self.passe() == 0:
                arret.wait(self.cfg.scrutation_s)


def _statut(corps: bytes) -> str | None:
    """Champ « statut » de la réponse du Cloud (« cree » ou « deja_recu »), s'il est lisible."""
    try:
        return json.loads(corps).get("statut")
    except (ValueError, AttributeError):
        return None

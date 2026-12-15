"""Envoyeur de l'Edge (B4, tâche S1-5) : envoyer au Cloud tout élément prêt, jusqu'à confirmation.

Entrée : les descripteurs de a-envoyer/ (docs/INTERFACES.md, section 5), déposés par le
découpeur (vidéo, segments) et le transcripteur (sous-titres).
Sortie : des PUT adressés par la clé vers l'API de réception du Cloud (F4, section 7).

Règles du contrat :
- ordre d'envoi : vidéo, puis sous-titres (les plus récents d'abord, D4), puis 360p, puis 480p
  (D1) ; les éléments d'une vidéo attendent que sa vidéo soit confirmée (sinon 404) ;
- 200 ou 201 : confirmé, le descripteur est déplacé dans envoye/ (D3 : sortie du buffer après
  confirmation seulement) ;
- 409 ou 422 : erreur journalisée, pas de nouvel essai ; comptée comme perte « refuse » ;
- tout le reste (404, 5xx, délai dépassé, Cloud injoignable) : nouvel essai plus tard.

Le PUT est idempotent : si la confirmation se perd (coupure après la réception), le même PUT
rejoué reçoit 200 « déjà reçu » et le descripteur part dans envoye/. Rien n'est perdu.

État de chaque élément (en attente, confirmé, refusé, perdu ; essais, prochain essai) : dans le
buffer SQLite (edge/buffer.py, S2-1), dont l'envoyeur est le seul écrivain. Le descripteur et le
fichier font foi pour le contenu : ils sont relus et l'empreinte vérifiée avant chaque envoi.

Encore simple : délai fixe entre deux essais, un envoi à la fois, une connexion neuve par
requête. Backoff exponentiel, envois simultanés et partage du débit viennent en S2-2.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from pydantic import ValidationError

from common.contrat import Descripteur
from edge.buffer import (
    A_ENVOYER,
    DESCRIPTEUR_ABSENT,
    DESCRIPTEUR_ILLISIBLE,
    EMPREINTE,
    FICHIER_ABSENT,
    REFUSE,
    Buffer,
    cle_du_nom,
)

log = logging.getLogger("edge.envoyeur")

CONFIRME = frozenset({200, 201})
REFUSE_HTTP = frozenset({409, 422})  # le Cloud ne changera pas d'avis : ne pas réessayer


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
    """Envoie au Cloud les éléments du buffer jusqu'à leur confirmation.

    À la construction, le buffer est vérifié (redémarrage après un arrêt brutal) : construire
    l'envoyeur avant de démarrer les autres blocs (edge/blocs.py).
    """

    def __init__(self, cfg: ConfigEnvoyeur) -> None:
        self.cfg = cfg
        url = urlsplit(cfg.cloud_url)
        self._https = url.scheme == "https"
        self._hote = url.hostname or ""
        self._port = url.port
        self._prefixe = url.path.rstrip("/")
        self.buffer = Buffer(cfg.racine)
        self.buffer.verifier()

    def a_envoyer(self) -> list[str]:
        """Inscrit les nouveaux descripteurs ; renvoie ceux à envoyer maintenant, dans l'ordre."""
        self.buffer.inscrire_nouveaux()
        return self.buffer.prochains()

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

    def _preparer(self, nom: str) -> tuple[Descripteur, Requete] | None:
        """Relit le descripteur et le fichier (ils font foi) ; None si l'élément est perdu."""
        try:
            d = Descripteur.model_validate_json((self.cfg.racine / A_ENVOYER / nom).read_bytes())
        except FileNotFoundError:
            return self._perdu(nom, DESCRIPTEUR_ABSENT)
        except (ValidationError, ValueError) as e:
            return self._perdu(nom, DESCRIPTEUR_ILLISIBLE, str(e))
        try:
            r = requete(d, self.cfg.racine)
        except FileNotFoundError:
            return self._perdu(nom, FICHIER_ABSENT)
        except (OSError, ValueError) as e:
            return self._perdu(nom, FICHIER_ABSENT, str(e))
        if hashlib.sha256(r.corps).hexdigest() != d.sha256:
            return self._perdu(nom, EMPREINTE)
        return d, r

    def _perdu(self, nom: str, raison: str, erreur: str | None = None) -> None:
        self.buffer.perdre(nom, raison, erreur)
        log.error("élément perdu", extra={"event": cle_du_nom(nom), "raison": raison,
                                          "erreur": erreur})
        return None

    def envoyer(self, nom: str) -> Descripteur | None:
        """Envoie un élément ; renvoie son descripteur s'il est confirmé (et dans envoye/).

        Lève CloudInjoignable si le Cloud ne répond pas : inutile d'essayer les suivants.
        """
        prepare = self._preparer(nom)
        if prepare is None:
            return None
        d, r = prepare
        champs = d.event_id().log_fields()
        debut = time.monotonic()
        try:
            code, corps = self._put(r)
        except CloudInjoignable as e:
            self.buffer.reporter(nom, str(e), self.cfg.delai_nouvel_essai_s)
            log.warning("cloud injoignable, nouvel essai plus tard",
                        extra={**champs, "erreur": str(e)})
            raise
        duree_ms = round((time.monotonic() - debut) * 1000, 1)
        details = {**champs, "http": code, "octets": len(r.corps), "duree_ms": duree_ms}
        texte = corps[:500].decode(errors="replace")
        if code in CONFIRME:
            self.buffer.confirmer(nom)
            log.info("élément confirmé", extra={**details, "statut": _statut(corps)})
            return d
        if code in REFUSE_HTTP:
            # Le Cloud ne changera pas d'avis : perte de raison « refuse », sans nouvel essai.
            self.buffer.perdre(nom, REFUSE, f"HTTP {code} : {texte}")
            log.error("élément refusé par le cloud, pas de nouvel essai",
                      extra={**details, "reponse": texte})
            return None
        self.buffer.reporter(nom, f"HTTP {code} : {texte}", self.cfg.delai_nouvel_essai_s)
        log.warning("élément non confirmé, nouvel essai plus tard",
                    extra={**details, "reponse": texte})
        return None

    def passe(self) -> int:
        """Un parcours de la file ; renvoie le nombre d'éléments confirmés."""
        confirmes = 0
        relister = True
        while relister:
            relister = False
            for nom in self.a_envoyer():
                try:
                    d = self.envoyer(nom)
                except CloudInjoignable:
                    return confirmes
                if d is not None:
                    confirmes += 1
                    if d.type == "video":
                        relister = True  # ses éléments ne sont plus bloqués : les prendre
                        break
        return confirmes

    def executer(self, arret: threading.Event) -> None:
        """Boucle du fil d'exécution de l'envoyeur, jusqu'à ce que `arret` soit levé."""
        log.info("envoyeur démarré", extra={"cloud_url": self.cfg.cloud_url})
        try:
            while not arret.is_set():
                if self.passe() == 0:
                    arret.wait(self.cfg.scrutation_s)
        finally:
            self.buffer.fermer()


def _statut(corps: bytes) -> str | None:
    """Champ « statut » de la réponse du Cloud (« cree » ou « deja_recu »), s'il est lisible."""
    try:
        return json.loads(corps).get("statut")
    except (ValueError, AttributeError):
        return None

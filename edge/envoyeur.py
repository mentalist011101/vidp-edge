"""Envoyeur de l'Edge (B4, S1-5 ; module d'envoi S2-2) : envoyer au Cloud tout élément prêt,
jusqu'à confirmation.

Entrée : le buffer (edge/buffer.py, S2-1), qui indexe les descripteurs de a-envoyer/ déposés par
le découpeur (vidéo, segments) et le transcripteur (sous-titres).
Sortie : des PUT adressés par la clé vers l'API de réception du Cloud (F4, docs/INTERFACES.md).

Règles du contrat :
- ordre d'envoi : vidéo, puis sous-titres (les plus récents d'abord, D4), puis 360p, puis
  audio Opus (#116, contrat de #20), puis 480p (D1) ; les éléments d'une vidéo attendent que
  sa vidéo soit confirmée (sinon 404) ;
- 200 ou 201 : confirmé, le descripteur est déplacé dans envoye/ (D3 : sortie du buffer après
  confirmation seulement) ;
- 403, 409 ou 422 : erreur journalisée, pas de nouvel essai ; comptée comme perte « refuse ».
  403 : le Cloud (Nginx, S5-1) refuse un nœud différent de celui du certificat de l'Edge ;
- tout le reste (404, 5xx, délai dépassé, Cloud injoignable) : nouvel essai plus tard.

Le PUT est idempotent : si la confirmation se perd, le même PUT rejoué reçoit 200 « déjà reçu ».

Module d'envoi (S2-2) :
- Envois simultanés limités (D4) : `envois_simultanes` fils d'envoi ne font que lire les fichiers
  et parler HTTP. Le fil de l'envoyeur (coordinateur) choisit les éléments, et il est le SEUL à
  écrire dans la base SQLite (décision S2-1) : les fils d'envoi lui rendent leurs résultats.
- Délais courts (S0-2) : délai de connexion court, délai par opération réseau (et non pour toute
  la requête : un gros segment sur un lien lent progresse, il n'est pas coupé).
- Nouvelle connexion après une erreur (S0-2 : une connexion TCP qui a traversé une coupure met
  ~2 s, voire bien plus après 2 min, à reprendre) ; sinon la connexion est réutilisée.
- Deux backoffs exponentiels plafonnés, avec ±20 % d'aléa (deux Edge ne se synchronisent pas) :
  * le LIEN : Cloud injoignable → plus aucun nouvel envoi pendant un délai qui double à chaque
    échec (plafond court, pour reprendre vite au retour du lien), puis une seule requête « sonde »
    à la fois jusqu'au premier succès ; l'élément n'est pas pénalisé ;
  * l'ÉLÉMENT : réponse HTTP non confirmée (5xx, 404…) → nouvel essai de cet élément après un délai
    qui double à chaque échec (plafond long : ne pas surcharger un Cloud en difficulté, D3).
- Partage du débit direct / rattrapage (D4, décision de Luciano du 2026-12-17) : un segment
  produit il y a plus de `seuil_rattrapage_s` (12 s, deux segments) est du rattrapage, les autres
  du direct. Le rattrapage reçoit `part_rattrapage` (30 %) des octets envoyés sur une fenêtre
  glissante de `fenetre_partage_s` (30 s), le direct le reste. La part est un plafond seulement
  quand les deux files attendent : une file vide laisse tout le débit à l'autre (« work
  conserving »). Vidéo et sous-titres passent avant, hors partage ; dans chaque file, 360p avant
  480p, puis le plus ancien d'abord. Le partage choisit l'ordre de départ des envois, il ne
  limite pas le débit lui-même : avec plusieurs envois simultanés, la part est approchée.

Paliers de dégradation, rattrapage depuis l'original et conservation des originaux (S2-3) :
edge/paliers.py, appelé par le coordinateur au plus une fois par seconde.

Politique adaptative (S3-2, D5) : edge/politique.py, évaluée par le coordinateur au plus une fois
toutes les 5 s, à partir des octets en attente, du palier et de l'état du lien.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import random
import ssl
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from pydantic import ValidationError

from common.contrat import Descripteur
from edge import metriques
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
from edge.paliers import ConfigPaliers, Gestion
from edge.politique import ConfigPolitique, Politique

log = logging.getLogger("edge.envoyeur")

CONFIRME = frozenset({200, 201})
REFUSE_HTTP = frozenset({403, 409, 422})  # le Cloud ne changera pas d'avis : ne pas réessayer
# Issue de chaque réponse, pour les métriques (#143).
ISSUES = {201: "confirme", 200: "deja_recu", 403: "refuse", 409: "refuse", 422: "refuse"}


@dataclass(frozen=True)
class ConfigEnvoyeur:
    racine: Path  # EDGE_BUFFER_DIR
    cloud_url: str  # EDGE_CLOUD_URL, ex. http://cloud:8000
    envois_simultanes: int = 2  # D4 : « 2 ou 3, à mesurer »
    delai_connexion_s: float = 3.0  # établir la connexion TCP
    delai_requete_s: float = 10.0  # chaque opération réseau ensuite (envoi d'un bloc, réponse)
    # Backoff de l'élément (réponse HTTP non confirmée) : base × 2^(échecs − 1), plafonné.
    essai_base_s: float = 1.0
    essai_plafond_s: float = 60.0
    # Backoff du lien (Cloud injoignable) : plafond court pour reprendre vite.
    lien_base_s: float = 0.5
    lien_plafond_s: float = 5.0
    alea: float = 0.2  # ±20 % sur chaque délai ; 0 pour des tests déterministes
    scrutation_s: float = 0.5  # attente quand il n'y a rien à envoyer
    # Partage direct / rattrapage (D4) ; valeurs de départ, à mesurer (S6).
    part_rattrapage: float = 0.3  # part des octets donnée au rattrapage quand tout attend
    fenetre_partage_s: float = 30.0
    seuil_rattrapage_s: float = 12.0  # âge au-delà duquel un segment est du rattrapage
    paliers: ConfigPaliers = field(default_factory=ConfigPaliers)  # S2-3
    politique: ConfigPolitique = field(default_factory=ConfigPolitique)  # S3-2
    # mTLS (S5-1, D9), avec une adresse https:// : CA qui a signé le certificat du Cloud (sinon
    # celles du système), certificat et clé de cet Edge, montés en fichiers au démarrage.
    tls_ca: Path | None = None  # EDGE_TLS_CA
    tls_cert: Path | None = None  # EDGE_TLS_CERT
    tls_cle: Path | None = None  # EDGE_TLS_CLE

    def __post_init__(self) -> None:
        schema = urlsplit(self.cloud_url).scheme
        if schema not in ("http", "https"):
            raise ValueError(f"cloud_url invalide : {self.cloud_url!r}")
        if (self.tls_cert is None) != (self.tls_cle is None):
            raise ValueError("tls_cert et tls_cle vont ensemble")
        if schema == "http" and (self.tls_ca or self.tls_cert):
            raise ValueError("certificats TLS donnés avec une adresse http://")
        if self.envois_simultanes < 1:
            raise ValueError("envois_simultanes doit valoir au moins 1")
        if not 0.0 <= self.part_rattrapage <= 1.0:
            raise ValueError("part_rattrapage doit être entre 0 et 1")


def backoff(echecs: int, base_s: float, plafond_s: float, alea: float = 0.0) -> float:
    """Délai avant le prochain essai après `echecs` échecs consécutifs (≥ 1)."""
    delai = min(plafond_s, base_s * 2 ** max(0, echecs - 1))
    if alea:
        delai *= random.uniform(1 - alea, 1 + alea)  # noqa: S311 (pas de la cryptographie)
    return delai


HORS_PARTAGE, DIRECT, RATTRAPAGE = "hors_partage", "direct", "rattrapage"


def _epoque(horodatage: str | None) -> float | None:
    """« 2026-12-14T09:01:48.412Z » → secondes depuis 1970 (None si absent ou illisible)."""
    if not horodatage:
        return None
    try:
        return datetime.strptime(horodatage, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
            tzinfo=UTC).timestamp()
    except ValueError:
        return None


@dataclass
class Partage:
    """Partage des octets entre direct et rattrapage sur une fenêtre glissante (D4)."""

    part_rattrapage: float = 0.3
    fenetre_s: float = 30.0
    seuil_s: float = 12.0
    _envois: deque[tuple[float, int, str]] = field(default_factory=deque)  # (instant, octets, flux)

    def flux(self, type_: str, produit: str | None, maintenant: float) -> str:
        """Vidéo et sous-titres : hors partage ; segment, bloc audio, morceau de l'original ou
        fin : direct ou rattrapage selon son âge. La fin est dans le partage pour garder sa
        priorité 5, après le 480p (contrat, section 5) : hors partage, elle passerait d'abord."""
        if type_ not in ("segment", "audio", "original", "fin"):
            return HORS_PARTAGE
        instant = _epoque(produit)
        if instant is not None and maintenant - instant > self.seuil_s:
            return RATTRAPAGE
        return DIRECT

    def octets(self, maintenant: float) -> dict[str, int]:
        while self._envois and self._envois[0][0] <= maintenant - self.fenetre_s:
            self._envois.popleft()
        totaux = {DIRECT: 0, RATTRAPAGE: 0}
        for _, n, flux in self._envois:
            totaux[flux] += n
        return totaux

    def choisir(self, direct: bool, rattrapage: bool, maintenant: float) -> str | None:
        """File servie au prochain envoi, parmi celles qui attendent (None si aucune)."""
        if not (direct and rattrapage):
            return DIRECT if direct else RATTRAPAGE if rattrapage else None
        totaux = self.octets(maintenant)
        envoyes = totaux[DIRECT] + totaux[RATTRAPAGE]
        # Le rattrapage passe tant qu'il est sous sa part ; à égalité (fenêtre vide), le direct.
        return RATTRAPAGE if totaux[RATTRAPAGE] < self.part_rattrapage * envoyes else DIRECT

    def noter(self, flux: str, octets: int, maintenant: float) -> None:
        if flux in (DIRECT, RATTRAPAGE):
            self._envois.append((maintenant, octets, flux))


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
    if d.type == "fin":  # vidéo terminée (#169) : corps {"dernier_segment", "fin"}
        return Requete(f"/api/v1/videos/{node}/{video}/fin", corps,
                       {"Content-Type": "application/json"})
    if d.type == "st":
        return Requete(f"/api/v1/sous-titres/{node}/{video}/{d.numero}", corps,
                       {"Content-Type": "application/json"})
    # Morceau de l'original : traitement « cloud » seulement, par l'appel des segments (contrat,
    # section 7, 2026-12-22 ; #117).
    if (d.type == "segment" and d.variante in ("360p", "480p")) or (
            d.type == "original" and d.variante == "original"):
        return Requete(f"/api/v1/segments/{node}/{video}/{d.variante}/{d.numero}", corps, {
            "Content-Type": "video/mp2t",
            "X-VidP-Sha256": d.sha256,
            "X-VidP-Duree-S": str(d.duree_s),
            "X-VidP-Debut-S": str(d.debut_s),
            "X-VidP-Reprise": str(d.reprise),
            "X-VidP-Produit": d.produit,
        })
    if d.type == "audio" and d.variante == "opus":
        return Requete(f"/api/v1/audio/{node}/{video}/{d.numero}", corps, {
            "Content-Type": "audio/ogg",
            "X-VidP-Sha256": d.sha256,
            "X-VidP-Duree-S": str(d.duree_s),
            "X-VidP-Debut-S": str(d.debut_s),
            "X-VidP-Reprise": str(d.reprise),
            "X-VidP-Produit": d.produit,
        })
    raise ValueError(f"élément non envoyable : type {d.type!r}, variante {d.variante!r}")


class CloudInjoignable(Exception):
    """Erreur réseau : connexion refusée, délai dépassé, réponse coupée."""


# --- Résultats rendus par les fils d'envoi au coordinateur ------------------------------------


@dataclass(frozen=True)
class Perdu:
    raison: str
    erreur: str | None = None


@dataclass(frozen=True)
class Reponse:
    descripteur: Descripteur
    code: int
    corps: bytes
    octets: int
    duree_ms: float


@dataclass(frozen=True)
class Injoignable:
    descripteur: Descripteur
    erreur: str


Resultat = Perdu | Reponse | Injoignable


class Client:
    """Connexions HTTP au Cloud : une par fil d'envoi, réutilisée, refaite après une erreur."""

    def __init__(self, cfg: ConfigEnvoyeur) -> None:
        url = urlsplit(cfg.cloud_url)
        self.cfg = cfg
        self._contexte: ssl.SSLContext | None = None
        if url.scheme == "https":
            # Le Cloud est vérifié (CA, nom ou adresse du certificat) ; l'Edge présente le sien.
            # Les fichiers sont lus ici : un certificat renouvelé sert au redémarrage.
            self._contexte = ssl.create_default_context(cafile=cfg.tls_ca)
            if cfg.tls_cert is not None:
                self._contexte.load_cert_chain(cfg.tls_cert, cfg.tls_cle)
        self._hote = url.hostname or ""
        self._port = url.port
        self._prefixe = url.path.rstrip("/")
        self._local = threading.local()
        self.connexions_ouvertes = 0  # nombre de connexions établies (pour les tests)

    def _connexion(self) -> http.client.HTTPConnection:
        connexion = getattr(self._local, "connexion", None)
        if connexion is None:
            if self._contexte is not None:
                connexion = http.client.HTTPSConnection(
                    self._hote, self._port, timeout=self.cfg.delai_connexion_s,
                    context=self._contexte)
            else:
                connexion = http.client.HTTPConnection(
                    self._hote, self._port, timeout=self.cfg.delai_connexion_s)
            connexion.connect()
            connexion.sock.settimeout(self.cfg.delai_requete_s)  # délai par opération ensuite
            self._local.connexion = connexion
            self.connexions_ouvertes += 1
        return connexion

    def fermer(self) -> None:
        connexion = getattr(self._local, "connexion", None)
        if connexion is not None:
            connexion.close()
            self._local.connexion = None

    def put(self, r: Requete) -> tuple[int, bytes]:
        try:
            connexion = self._connexion()
            connexion.request("PUT", self._prefixe + r.chemin, body=r.corps, headers=r.entetes)
            reponse = connexion.getresponse()
            corps = reponse.read()
        except (OSError, http.client.HTTPException) as e:  # TimeoutError est un OSError
            self.fermer()  # nouvelle connexion au prochain essai (S0-2)
            raise CloudInjoignable(f"{type(e).__name__}: {e}") from e
        if reponse.will_close:
            self.fermer()
        return reponse.status, corps


class Envoyeur:
    """Envoie au Cloud les éléments du buffer jusqu'à leur confirmation.

    À la construction, le buffer est vérifié (redémarrage après un arrêt brutal) : construire
    l'envoyeur avant de démarrer les autres blocs (edge/blocs.py).
    """

    def __init__(self, cfg: ConfigEnvoyeur) -> None:
        self.cfg = cfg
        self.client = Client(cfg)
        self.buffer = Buffer(cfg.racine)
        self.buffer.verifier()
        self._echecs_http: dict[str, int] = {}  # échecs consécutifs par élément
        self._echecs_lien = 0  # échecs consécutifs du lien
        self._lien_rouvert = 0.0  # instant (monotonic) où les envois peuvent reprendre
        self.partage = Partage(cfg.part_rattrapage, cfg.fenetre_partage_s, cfg.seuil_rattrapage_s)
        self.gestion = Gestion(self.buffer, cfg.paliers)
        self.politique = Politique(cfg.racine, cfg.politique)
        self._mesure = float("-inf")  # instant (monotonic) des dernières jauges (S4-1)

    def a_envoyer(self) -> list[str]:
        """Inscrit les nouveaux descripteurs ; renvoie ceux à envoyer maintenant, dans l'ordre."""
        self.buffer.inscrire_nouveaux()
        return self.buffer.prochains()

    def choisir(self, places: int, exclus: set[str] | None = None) -> list[str]:
        """Jusqu'à `places` éléments à lancer maintenant : vidéo et sous-titres d'abord, puis
        direct et rattrapage selon le partage. Note les octets de chaque élément choisi."""
        self.buffer.inscrire_nouveaux()
        files: dict[str, deque] = {HORS_PARTAGE: deque(), DIRECT: deque(), RATTRAPAGE: deque()}
        maintenant = time.time()
        for r in self.buffer.candidats():
            if not exclus or r["descripteur"] not in exclus:
                files[self.partage.flux(r["type"], r["produit"], maintenant)].append(r)
        choisis: list[str] = []
        while len(choisis) < places:
            instant = time.monotonic()
            flux = (HORS_PARTAGE if files[HORS_PARTAGE] else
                    self.partage.choisir(bool(files[DIRECT]), bool(files[RATTRAPAGE]), instant))
            if flux is None:
                break
            r = files[flux].popleft()
            self.partage.noter(flux, r["octets"] or 0, instant)
            if flux != HORS_PARTAGE:
                self.buffer.marquer_flux(r["descripteur"], flux)
            choisis.append(r["descripteur"])
        return choisis

    @property
    def lien_coupe(self) -> bool:
        """Vrai depuis un échec réseau jusqu'au premier succès."""
        return self._echecs_lien > 0

    def attente_lien_s(self) -> float:
        return max(0.0, self._lien_rouvert - time.monotonic())

    # Travail d'un fil d'envoi : lecture des fichiers et HTTP, aucune écriture dans la base

    def traiter(self, nom: str) -> Resultat:
        try:
            d = Descripteur.model_validate_json((self.cfg.racine / A_ENVOYER / nom).read_bytes())
        except FileNotFoundError:
            return Perdu(DESCRIPTEUR_ABSENT)
        except (ValidationError, ValueError) as e:
            return Perdu(DESCRIPTEUR_ILLISIBLE, str(e))
        try:
            r = requete(d, self.cfg.racine)
        except FileNotFoundError:
            return Perdu(FICHIER_ABSENT)
        except (OSError, ValueError) as e:
            return Perdu(FICHIER_ABSENT, str(e))
        if hashlib.sha256(r.corps).hexdigest() != d.sha256:
            return Perdu(EMPREINTE)
        debut = time.monotonic()
        try:
            code, corps = self.client.put(r)
        except CloudInjoignable as e:
            return Injoignable(d, str(e))
        return Reponse(d, code, corps, len(r.corps), round((time.monotonic() - debut) * 1000, 1))

    # Coordinateur : seul écrivain de la base

    def appliquer(self, nom: str, resultat: Resultat) -> Descripteur | None:
        """Enregistre le résultat d'un envoi ; renvoie le descripteur s'il est confirmé."""
        if isinstance(resultat, Perdu):
            self.buffer.perdre(nom, resultat.raison, resultat.erreur)
            self._mesure = float("-inf")  # pertes changées : jauges au prochain tour
            log.error("élément perdu", extra={"event": cle_du_nom(nom),
                                              "raison": resultat.raison,
                                              "erreur": resultat.erreur})
            return None
        champs = resultat.descripteur.event_id().log_fields()
        variante = resultat.descripteur.variante or resultat.descripteur.type
        if isinstance(resultat, Injoignable):
            metriques.envois.labels(variante, "reseau").inc()
            self._echec_lien()
            # L'élément n'y est pour rien : il repart dès que le lien rouvre.
            self.buffer.reporter(nom, resultat.erreur, 0.0)
            log.warning("cloud injoignable, envois suspendus",
                        extra={**champs, "erreur": resultat.erreur,
                               "echecs_lien": self._echecs_lien,
                               "reprise_dans_s": round(self.attente_lien_s(), 2)})
            return None
        if self._echecs_lien:
            log.info("lien rétabli", extra={"echecs_lien": self._echecs_lien})
        self._echecs_lien = 0
        code = resultat.code
        details = {**champs, "http": code, "octets": resultat.octets,
                   "duree_ms": resultat.duree_ms}
        texte = resultat.corps[:500].decode(errors="replace")
        metriques.duree_requete.observe(resultat.duree_ms / 1000)
        metriques.envois.labels(variante, ISSUES.get(code, "erreur_cloud")).inc()
        if code in CONFIRME:
            self._mesurer_confirme(nom, resultat, variante)
            self.buffer.confirmer(nom)
            self._echecs_http.pop(nom, None)
            log.info("élément confirmé", extra={**details, "statut": _statut(resultat.corps)})
            return resultat.descripteur
        if code in REFUSE_HTTP:
            self.buffer.perdre(nom, REFUSE, f"HTTP {code} : {texte}")
            self._echecs_http.pop(nom, None)
            log.error("élément refusé par le cloud, pas de nouvel essai",
                      extra={**details, "reponse": texte})
            return None
        echecs = self._echecs_http.get(nom, 0) + 1
        self._echecs_http[nom] = echecs
        delai = backoff(echecs, self.cfg.essai_base_s, self.cfg.essai_plafond_s, self.cfg.alea)
        self.buffer.reporter(nom, f"HTTP {code} : {texte}", delai)
        log.warning("élément non confirmé, nouvel essai plus tard",
                    extra={**details, "reponse": texte, "echecs": echecs,
                           "nouvel_essai_dans_s": round(delai, 2)})
        return None

    def _mesurer_confirme(self, nom: str, resultat: Reponse, variante: str) -> None:
        """Octets et séjour sur l'Edge d'un élément confirmé (S4-1, #143)."""
        d = resultat.descripteur
        ligne = self.buffer.ligne(nom)
        partage = d.type in ("segment", "audio", "original", "fin")
        flux = ligne["flux"] if ligne is not None and partage else HORS_PARTAGE
        metriques.octets_confirmes.labels(variante, flux).inc(resultat.octets)
        produit = _epoque(d.produit)
        if produit is not None:
            metriques.sejour_edge.labels(variante).observe(max(0.0, time.time() - produit))

    def mesurer(self, forcer: bool = False) -> None:
        """Jauges du buffer, du palier et du lien (S4-1, #143), au plus une fois par période."""
        maintenant = time.monotonic()
        if not forcer and maintenant - self._mesure < self.cfg.paliers.periode_s:
            return
        self._mesure = maintenant
        n, octets = self.buffer.backlog()
        metriques.attente_elements.set(n)
        metriques.attente_octets.set(octets)
        metriques.palier.set(self.gestion.paliers.palier)
        metriques.lien_coupe.set(1 if self.lien_coupe else 0)
        metriques.originaux_octets.set(self.buffer.octets_originaux())
        for raison, valeur in self.buffer.pertes().items():
            metriques.pertes.labels(raison).set(valeur)

    def _echec_lien(self) -> None:
        self._echecs_lien += 1
        delai = backoff(self._echecs_lien, self.cfg.lien_base_s, self.cfg.lien_plafond_s,
                        self.cfg.alea)
        self._lien_rouvert = max(self._lien_rouvert, time.monotonic() + delai)

    def _places(self, en_cours: int) -> int:
        """Envois qu'on peut lancer maintenant : aucun si le lien est en attente, une sonde à la
        fois tant qu'il n'a pas répondu, sinon jusqu'à la limite."""
        if self.attente_lien_s() > 0:
            return 0
        limite = 1 if self.lien_coupe else self.cfg.envois_simultanes
        return max(0, limite - en_cours)

    def passe(self, pool: ThreadPoolExecutor | None = None) -> int:
        """Envoie tout ce qui est prêt, chaque élément au plus une fois ; attend la fin des envois
        lancés. Renvoie le nombre d'éléments confirmés."""
        if pool is None:
            with ThreadPoolExecutor(self.cfg.envois_simultanes, "envoi") as p:
                return self.passe(p)
        confirmes = 0
        tentes: set[str] = set()
        en_cours: dict[Future[Resultat], str] = {}
        while True:
            self.gestion.tour(set(en_cours.values()))
            self._politique()
            self.mesurer()
            places = self._places(len(en_cours))
            if places:
                for nom in self.choisir(places, tentes):
                    tentes.add(nom)
                    en_cours[pool.submit(self.traiter, nom)] = nom
            if not en_cours:
                return confirmes
            finis, _ = wait(en_cours, return_when=FIRST_COMPLETED)
            for futur in finis:
                nom = en_cours.pop(futur)
                if self.appliquer(nom, futur.result()) is not None:
                    confirmes += 1

    def _politique(self) -> None:
        """Politique adaptative (S3-2), au plus une fois par période."""
        if self.politique.pret():
            self.politique.tour(self.buffer.backlog()[1], self.cfg.paliers.plafond_envoi,
                                self.gestion.paliers.palier, self.lien_coupe)

    def executer(self, arret: threading.Event) -> None:
        """Boucle du fil d'exécution de l'envoyeur, jusqu'à ce que `arret` soit levé."""
        log.info("envoyeur démarré", extra={"cloud_url": self.cfg.cloud_url,
                                            "envois_simultanes": self.cfg.envois_simultanes})
        try:
            with ThreadPoolExecutor(self.cfg.envois_simultanes, "envoi") as pool:
                while not arret.is_set():
                    if self.passe(pool) == 0:
                        attente = self.attente_lien_s() or self.cfg.scrutation_s
                        arret.wait(min(attente, self.cfg.scrutation_s * 4))
        finally:
            self.gestion.fermer()
            self.buffer.fermer()


def _statut(corps: bytes) -> str | None:
    """Champ « statut » de la réponse du Cloud (« cree » ou « deja_recu »), s'il est lisible."""
    try:
        return json.loads(corps).get("statut")
    except (ValueError, AttributeError):
        return None

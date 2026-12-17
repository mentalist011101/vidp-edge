"""Buffer de l'Edge (tâche S2-1, D4) : fichiers + index SQLite tenu par l'envoyeur seul.

Décision du 2026-12-15 (option A) : les fichiers font foi pour le contenu, la base pour l'état.

- Contenu : les producteurs (découpeur, transcripteur) écrivent comme avant, sans rien savoir
  de SQLite : fichier de données, puis descripteur dans a-envoyer/ (« .tmp » puis renommage).
  C'est le contrat (docs/INTERFACES.md, section 5).
- État : l'envoyeur inscrit chaque nouveau descripteur dans la base (étape « inscription » de
  D4), puis y suit l'élément : en attente, confirmé, refusé ou perdu ; essais et prochain essai.
  Un seul fil (celui de l'envoyeur) écrit dans la base.

Durabilité : journal WAL et synchronous=FULL, le réglage le plus sûr (chaque transaction validée
est sur le disque). D4 demande de le choisir par la mesure : à faire dans un spike.

Vérification au redémarrage (`verifier`), à lancer avant que les autres blocs ne démarrent :
1. un descripteur « .tmp » laissé par un producteur tué avant le renommage est publié s'il est
   complet et que son fichier a la bonne empreinte ; sinon il est supprimé et compté perdu ;
2. un élément confirmé dont le descripteur est resté dans a-envoyer/ (arrêt entre la
   confirmation et le déplacement) est déplacé dans envoye/, sans nouvel envoi ;
3. chaque élément en attente doit avoir son descripteur et un fichier à la bonne empreinte ;
   sinon il est compté perdu, avec sa raison ;
4. les descripteurs pas encore inscrits (arrêt entre le renommage et l'inscription) le sont.

Pertes (docs/PROTOCOLE.md : produits − reçus une seule fois) : comptées par raison dans la table
compteurs, jamais en silence. Un élément refusé par le Cloud (409, 422) est une perte de raison
« refuse ». Rien n'est jeté : le descripteur d'un élément perdu ou refusé reste dans a-envoyer/.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from common.contrat import Descripteur
from common.fichiers import sha256
from common.timeutil import utc_now

log = logging.getLogger("edge.buffer")

A_ENVOYER = "a-envoyer"
ENVOYE = "envoye"
BASE = "buffer.sqlite3"
VERSION_SCHEMA = 1

# Raisons de perte : chacune a son compteur « pertes.<raison> ».
FICHIER_ABSENT = "fichier_absent"
EMPREINTE = "empreinte"
REFUSE = "refuse"
DESCRIPTEUR_ABSENT = "descripteur_absent"
DESCRIPTEUR_ILLISIBLE = "descripteur_illisible"
DESCRIPTEUR_INCOMPLET = "descripteur_incomplet"
RAISONS = (FICHIER_ABSENT, EMPREINTE, REFUSE, DESCRIPTEUR_ABSENT, DESCRIPTEUR_ILLISIBLE,
           DESCRIPTEUR_INCOMPLET)

_PRIORITE = {"video": 0, "st": 1, "360p": 2, "480p": 3}
_PRIORITE_INCONNUE = 99

_SCHEMA = """
CREATE TABLE IF NOT EXISTS elements (
    cle             TEXT PRIMARY KEY,           -- EventId.key()
    descripteur     TEXT NOT NULL UNIQUE,       -- nom du fichier dans a-envoyer/
    type            TEXT,                       -- video | segment | st (NULL si illisible)
    video           TEXT,
    numero          INTEGER,
    variante        TEXT,
    fichier         TEXT,                       -- chemin relatif à la racine du buffer
    octets          INTEGER,
    sha256          TEXT,
    priorite        INTEGER NOT NULL,           -- 0 vidéo, 1 sous-titres, 2 360p, 3 480p
    ordre           INTEGER NOT NULL,           -- tri dans la priorité (sous-titres : −numéro)
    flux            TEXT NOT NULL DEFAULT 'direct' CHECK (flux IN ('direct', 'rattrapage')),
    etat            TEXT NOT NULL
                    CHECK (etat IN ('en_attente', 'confirme', 'refuse', 'perdu')),
    raison          TEXT,                       -- raison de la perte (refuse, perdu)
    essais          INTEGER NOT NULL DEFAULT 0,
    prochain_essai  REAL NOT NULL DEFAULT 0,    -- horloge murale (s), survit au redémarrage
    derniere_erreur TEXT,
    produit         TEXT,                       -- horodatage du producteur (descripteur)
    inscrit         TEXT NOT NULL,              -- horodatage de l'inscription
    confirme        TEXT                        -- horodatage de la confirmation du Cloud
);
CREATE INDEX IF NOT EXISTS elements_file ON elements (etat, priorite, prochain_essai);
CREATE TABLE IF NOT EXISTS compteurs (
    nom    TEXT PRIMARY KEY,
    valeur INTEGER NOT NULL
);
"""


def priorite(d: Descripteur) -> tuple[int, int]:
    """Priorité et ordre d'envoi : vidéo, sous-titres (récents d'abord), 360p, 480p."""
    if d.type == "video":
        return _PRIORITE["video"], 0
    numero = d.numero or 0
    if d.type == "st":
        return _PRIORITE["st"], -numero
    return _PRIORITE.get(d.variante or "", _PRIORITE_INCONNUE), numero


def cle_du_nom(nom: str) -> str:
    """Clé déduite du nom d'un descripteur (« __ » → « / », sans « .json »)."""
    return nom.removesuffix(".json").replace("__", "/")


def _deplacer(source: Path, destination: Path) -> None:
    """Renommage atomique (point isolé pour les tests d'arrêt brutal)."""
    os.replace(source, destination)


class Buffer:
    """Index SQLite des éléments à envoyer. Un seul fil doit l'utiliser (celui de l'envoyeur)."""

    def __init__(self, racine: Path) -> None:
        self.racine = racine
        self.a_envoyer = racine / A_ENVOYER
        self.envoye = racine / ENVOYE
        for dossier in (self.a_envoyer, self.envoye):
            dossier.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False : la base est ouverte au démarrage puis utilisée par le fil de
        # l'envoyeur ; il reste le seul à s'en servir.
        self._db = sqlite3.connect(racine / BASE, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, VERSION_SCHEMA):
            raise RuntimeError(f"schéma du buffer inconnu : version {version}")
        self._db.executescript(_SCHEMA)
        self._db.execute(f"PRAGMA user_version={VERSION_SCHEMA}")
        self._connus: set[str] = {
            r[0] for r in self._db.execute("SELECT descripteur FROM elements")
        }

    def fermer(self) -> None:
        self._db.close()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def _compter(self, raison: str, n: int = 1) -> None:
        self._db.execute(
            "INSERT INTO compteurs (nom, valeur) VALUES (?, ?)"
            " ON CONFLICT (nom) DO UPDATE SET valeur = valeur + excluded.valeur",
            (f"pertes.{raison}", n),
        )

    # Inscription

    def _inserer(self, nom: str, d: Descripteur | None, etat: str = "en_attente",
                 raison: str | None = None) -> None:
        prio, ordre = priorite(d) if d is not None else (_PRIORITE_INCONNUE, 0)
        with self._transaction():
            self._db.execute(
                "INSERT INTO elements (cle, descripteur, type, video, numero, variante, fichier,"
                " octets, sha256, priorite, ordre, etat, raison, produit, inscrit)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cle_du_nom(nom) if d is None else d.cle, nom,
                 *((d.type, d.video, d.numero, d.variante, d.fichier, d.octets, d.sha256)
                   if d is not None else (None,) * 7),
                 prio, ordre, etat, raison, d.produit if d is not None else None, utc_now()),
            )
            if raison is not None:
                self._compter(raison)
        self._connus.add(nom)

    def inscrire_nouveaux(self) -> int:
        """Inscrit les descripteurs de a-envoyer/ encore inconnus ; renvoie leur nombre."""
        inscrits = 0
        for chemin in sorted(self.a_envoyer.glob("*.json")):  # *.json.tmp exclus
            nom = chemin.name
            if nom in self._connus:
                continue
            try:
                d = Descripteur.model_validate_json(chemin.read_bytes())
            except FileNotFoundError:
                continue
            except (ValidationError, ValueError) as e:
                # Publié par renommage atomique : illisible = défaut du producteur. Compté.
                self._inserer(nom, None, "perdu", DESCRIPTEUR_ILLISIBLE)
                log.error("descripteur illisible, compté perdu",
                          extra={"descripteur": nom, "erreur": str(e)})
                continue
            if d.nom_fichier() != nom:
                self._inserer(nom, None, "perdu", DESCRIPTEUR_ILLISIBLE)
                log.error("nom de descripteur différent de sa clé, compté perdu",
                          extra={"descripteur": nom, "event": d.cle})
                continue
            self._inserer(nom, d)
            inscrits += 1
        return inscrits

    # File d'envoi

    def prochains(self, limite: int | None = None) -> list[str]:
        """Noms des descripteurs à envoyer maintenant, dans l'ordre d'envoi."""
        return [r["descripteur"] for r in self.candidats(limite)]

    def candidats(self, limite: int | None = None) -> list[sqlite3.Row]:
        """Éléments à envoyer maintenant, dans l'ordre d'envoi (descripteur, type, variante,
        octets, produit), pour le partage direct / rattrapage de l'envoyeur.

        Les éléments d'une vidéo pas encore confirmée attendent : le Cloud répondrait 404.
        """
        return self._db.execute(
            "SELECT descripteur, type, variante, octets, produit FROM elements"
            " WHERE etat = 'en_attente' AND prochain_essai <= ?"
            " AND (type = 'video' OR video NOT IN"
            "      (SELECT video FROM elements WHERE type = 'video' AND etat = 'en_attente'))"
            " ORDER BY priorite, video, ordre LIMIT ?",
            (time.time(), -1 if limite is None else limite),  # LIMIT -1 : sans limite
        ).fetchall()

    def marquer_flux(self, nom: str, flux: str) -> None:
        """Flux (direct ou rattrapage) dans lequel l'élément est parti la dernière fois."""
        with self._transaction():
            self._db.execute("UPDATE elements SET flux = ? WHERE descripteur = ? AND flux <> ?",
                             (flux, nom, flux))

    def confirmer(self, nom: str) -> None:
        """Confirmé par le Cloud : état validé dans la base, PUIS descripteur dans envoye/.

        Un arrêt entre les deux est réparé par `verifier` sans nouvel envoi.
        """
        with self._transaction():
            self._db.execute(
                "UPDATE elements SET etat = 'confirme', confirme = ?, essais = essais + 1"
                " WHERE descripteur = ?", (utc_now(), nom))
        _deplacer(self.a_envoyer / nom, self.envoye / nom)

    def reporter(self, nom: str, erreur: str, delai_s: float) -> None:
        """Non confirmé : nouvel essai dans `delai_s` secondes."""
        with self._transaction():
            self._db.execute(
                "UPDATE elements SET essais = essais + 1, prochain_essai = ?,"
                " derniere_erreur = ? WHERE descripteur = ?",
                (time.time() + delai_s, erreur[:500], nom))

    def perdre(self, nom: str, raison: str, erreur: str | None = None) -> None:
        """Élément qui n'arrivera jamais au Cloud : compté perdu (ou refusé) avec sa raison."""
        etat = "refuse" if raison == REFUSE else "perdu"
        with self._transaction():
            self._db.execute(
                "UPDATE elements SET etat = ?, raison = ?, derniere_erreur = ?"
                " WHERE descripteur = ?",
                (etat, raison, erreur[:500] if erreur else None, nom))
            self._compter(raison)

    # Lecture de l'état

    def pertes(self) -> dict[str, int]:
        """Pertes par raison (toutes les raisons, 0 compris)."""
        valeurs = dict(self._db.execute(
            "SELECT substr(nom, 8), valeur FROM compteurs WHERE nom LIKE 'pertes.%'"))
        return {r: valeurs.get(r, 0) for r in RAISONS}

    def etats(self) -> dict[str, int]:
        return dict(self._db.execute("SELECT etat, count(*) FROM elements GROUP BY etat"))

    def backlog(self) -> tuple[int, int]:
        """Éléments en attente : nombre et octets (définition « backlog » du protocole)."""
        n, octets = self._db.execute(
            "SELECT count(*), coalesce(sum(octets), 0) FROM elements WHERE etat = 'en_attente'"
        ).fetchone()
        return n, octets

    def ligne(self, nom: str) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM elements WHERE descripteur = ?", (nom,)).fetchone()

    # Vérification au redémarrage

    def verifier(self) -> dict[str, int]:
        """Remet fichiers et base en accord après un arrêt brutal ; renvoie un bilan."""
        bilan = {"repris_tmp": 0, "incomplets_tmp": 0, "deplaces": 0, "perdus": 0,
                 "inscrits": 0, "en_attente": 0}
        self._reprendre_tmp(bilan)
        for r in self._db.execute(
                "SELECT descripteur FROM elements WHERE etat = 'confirme'").fetchall():
            if (self.a_envoyer / r[0]).exists():
                _deplacer(self.a_envoyer / r[0], self.envoye / r[0])
                bilan["deplaces"] += 1
                log.info("confirmé avant l'arrêt, déplacé sans nouvel envoi",
                         extra={"event": cle_du_nom(r[0])})
        for r in self._db.execute(
                "SELECT descripteur, fichier, sha256 FROM elements WHERE etat = 'en_attente'"
        ).fetchall():
            raison = self._controler(r["descripteur"], r["fichier"], r["sha256"])
            if raison is not None:
                self.perdre(r["descripteur"], raison, "vérification au redémarrage")
                bilan["perdus"] += 1
                log.error("élément perdu", extra={"event": cle_du_nom(r["descripteur"]),
                                                  "raison": raison})
        with self._transaction():
            self._db.execute("UPDATE elements SET prochain_essai = 0 WHERE etat = 'en_attente'")
        bilan["inscrits"] = self.inscrire_nouveaux()
        bilan["en_attente"] = self.backlog()[0]
        log.info("buffer vérifié", extra={**bilan, "pertes": self.pertes()})
        return bilan

    def _controler(self, nom: str, fichier: str, empreinte: str) -> str | None:
        """Raison de perte d'un élément en attente, ou None s'il est intact."""
        if not (self.a_envoyer / nom).exists():
            return DESCRIPTEUR_ABSENT
        chemin = self.racine / fichier
        if not chemin.is_file():
            return FICHIER_ABSENT
        if sha256(chemin) != empreinte:
            return EMPREINTE
        return None

    def _reprendre_tmp(self, bilan: dict[str, int]) -> None:
        """Descripteurs « .tmp » d'un producteur tué avant le renommage."""
        for tmp in sorted(self.a_envoyer.glob("*.json.tmp")):
            nom = tmp.name.removesuffix(".tmp")
            try:
                d = Descripteur.model_validate_json(tmp.read_bytes())
                complet = (d.nom_fichier() == nom and (self.racine / d.fichier).is_file()
                           and sha256(self.racine / d.fichier) == d.sha256)
            except (ValidationError, ValueError):
                complet = False
            if complet and not (self.a_envoyer / nom).exists() and nom not in self._connus:
                _deplacer(tmp, self.a_envoyer / nom)  # finir la publication interrompue
                bilan["repris_tmp"] += 1
                log.warning("descripteur .tmp complet, publication terminée",
                            extra={"event": cle_du_nom(nom)})
                continue
            if (self.a_envoyer / nom).exists() or nom in self._connus:
                tmp.unlink()  # déjà publié : le .tmp est un reste sans conséquence
                continue
            tmp.unlink()
            with self._transaction():
                self._compter(DESCRIPTEUR_INCOMPLET)
            bilan["incomplets_tmp"] += 1
            log.error("descripteur .tmp incomplet, compté perdu",
                      extra={"event": cle_du_nom(nom)})


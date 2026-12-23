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

Paliers de dégradation (S2-3, D4 ; logique dans edge/paliers.py) : un segment peut être
« différé » : il n'est plus envoyé, et son fichier est supprimé seulement si des morceaux de
l'original le couvrent (il sera réencodé depuis l'original au rattrapage). Son descripteur reste
dans a-envoyer/ : le découpeur ne le republie pas. Les morceaux de l'original (file originaux/,
jamais envoyés) sont indexés dans la table `originaux`, pour les protéger puis les supprimer.
"""

from __future__ import annotations

import json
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
ORIGINAUX = "originaux"
# État du buffer (S2-3) écrit par l'envoyeur : palier, jauge, refus des nouvelles vidéos. Lu par
# le découpeur avant de commencer une vidéo, et par un humain.
ETAT_BUFFER = "etat-buffer.json"
BASE = "buffer.sqlite3"
VERSION_SCHEMA = 3  # 2 (S2-3) : état « differe », bornes, originaux ; 3 (#116) : audio Opus

# Raisons de perte : chacune a son compteur « pertes.<raison> ».
FICHIER_ABSENT = "fichier_absent"
EMPREINTE = "empreinte"
REFUSE = "refuse"
DESCRIPTEUR_ABSENT = "descripteur_absent"
DESCRIPTEUR_ILLISIBLE = "descripteur_illisible"
DESCRIPTEUR_INCOMPLET = "descripteur_incomplet"
ORIGINAL_ABSENT = "original_absent"  # segment différé sans fichier ni original pour le refaire
RATTRAPAGE_ECHOUE = "rattrapage_echoue"  # réencodage depuis l'original impossible
RAISONS = (FICHIER_ABSENT, EMPREINTE, REFUSE, DESCRIPTEUR_ABSENT, DESCRIPTEUR_ILLISIBLE,
           DESCRIPTEUR_INCOMPLET, ORIGINAL_ABSENT, RATTRAPAGE_ECHOUE)
# États définitifs : l'élément ne partira plus (il ne protège plus son original).
DEFINITIFS = ("confirme", "refuse", "perdu")
TOLERANCE_S = 0.05  # écart admis entre bornes de morceaux et de segments (arrondis au ms)

# Ordre d'envoi (contrat de #20) : vidéo, sous-titres, 360p, audio Opus, 480p. L'original n'est
# envoyé qu'en traitement « cloud » (#117), où il est la seule donnée : rang du 360p.
_PRIORITE = {"video": 0, "st": 1, "360p": 2, "original": 2, "opus": 3, "480p": 4}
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
    priorite        INTEGER NOT NULL,           -- 0 vidéo, 1 st, 2 360p, 3 opus, 4 480p
    ordre           INTEGER NOT NULL,           -- tri dans la priorité (sous-titres : −numéro)
    flux            TEXT NOT NULL DEFAULT 'direct' CHECK (flux IN ('direct', 'rattrapage')),
    etat            TEXT NOT NULL
                    CHECK (etat IN ('en_attente', 'differe', 'confirme', 'refuse', 'perdu')),
    raison          TEXT,                       -- raison de la perte (refuse, perdu)
    essais          INTEGER NOT NULL DEFAULT 0,
    prochain_essai  REAL NOT NULL DEFAULT 0,    -- horloge murale (s), survit au redémarrage
    derniere_erreur TEXT,
    produit         TEXT,                       -- horodatage du producteur (descripteur)
    inscrit         TEXT NOT NULL,              -- horodatage de l'inscription
    confirme        TEXT,                       -- horodatage de la confirmation du Cloud
    debut_s         REAL,                       -- bornes du segment dans la vidéo (S2-3)
    duree_s         REAL,
    differe         TEXT                        -- horodatage du dernier passage en « differe »
);
CREATE INDEX IF NOT EXISTS elements_file ON elements (etat, priorite, prochain_essai);
CREATE INDEX IF NOT EXISTS elements_video ON elements (video, variante, debut_s);
CREATE TABLE IF NOT EXISTS originaux (
    descripteur TEXT PRIMARY KEY,               -- nom du fichier dans originaux/
    cle         TEXT NOT NULL,
    video       TEXT NOT NULL,
    numero      INTEGER NOT NULL,
    fichier     TEXT NOT NULL,
    octets      INTEGER NOT NULL,
    debut_s     REAL NOT NULL,
    duree_s     REAL NOT NULL,
    etat        TEXT NOT NULL DEFAULT 'garde' CHECK (etat IN ('garde', 'supprime')),
    inscrit     TEXT NOT NULL,
    supprime    TEXT
);
CREATE INDEX IF NOT EXISTS originaux_video ON originaux (video, debut_s);
CREATE TABLE IF NOT EXISTS compteurs (
    nom    TEXT PRIMARY KEY,
    valeur INTEGER NOT NULL
);
"""


def priorite(d: Descripteur) -> tuple[int, int]:
    """Priorité et ordre d'envoi : vidéo, fin, sous-titres (récents d'abord), 360p, audio, 480p."""
    if d.type == "video":
        return _PRIORITE["video"], 0
    if d.type == "fin":  # juste après la vidéo : quelques octets ; le Cloud ferme les listes
        return _PRIORITE["video"], 1  # HLS quand la suite continue atteint dernier_segment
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
        if version not in (0, 1, 2, VERSION_SCHEMA):
            raise RuntimeError(f"schéma du buffer inconnu : version {version}")
        if version == 1:
            self._migrer_1_vers_2()
        if version in (1, 2):
            self._migrer_2_vers_3()
        self._db.executescript(_SCHEMA)
        self._db.execute(f"PRAGMA user_version={VERSION_SCHEMA}")
        self._connus: set[str] = {
            r[0] for r in self._db.execute("SELECT descripteur FROM elements")
        }
        self._originaux_connus: set[str] = {
            r[0] for r in self._db.execute("SELECT descripteur FROM originaux")
        }

    def _migrer_2_vers_3(self) -> None:
        """L'audio Opus s'insère entre le 360p et le 480p : le 480p passe de 3 à 4."""
        with self._transaction():
            self._db.execute("UPDATE elements SET priorite = 4 WHERE variante = '480p'")
            self._db.execute("PRAGMA user_version=3")

    def _migrer_1_vers_2(self) -> None:
        """Schéma 1 (S2-1) → 2 (S2-3) : SQLite ne modifie pas une contrainte CHECK ; la table
        est recréée, puis les bornes des segments sont relues dans leurs descripteurs."""
        colonnes = ("cle, descripteur, type, video, numero, variante, fichier, octets, sha256,"
                    " priorite, ordre, flux, etat, raison, essais, prochain_essai,"
                    " derniere_erreur, produit, inscrit, confirme")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            self._db.execute("ALTER TABLE elements RENAME TO elements_v1")
            self._db.execute("DROP INDEX IF EXISTS elements_file")
            for instruction in _SCHEMA.split(";"):  # executescript validerait la transaction
                if instruction.strip():
                    self._db.execute(instruction)
            self._db.execute(f"INSERT INTO elements ({colonnes})"  # noqa: S608 (constante)
                             f" SELECT {colonnes} FROM elements_v1")
            self._db.execute("DROP TABLE elements_v1")
            for r in self._db.execute(
                    "SELECT descripteur FROM elements WHERE type = 'segment'").fetchall():
                for dossier in (A_ENVOYER, ENVOYE):
                    chemin = self.racine / dossier / r[0]
                    try:
                        d = Descripteur.model_validate_json(chemin.read_bytes())
                    except (OSError, ValidationError, ValueError):
                        continue
                    self._db.execute(
                        "UPDATE elements SET debut_s = ?, duree_s = ? WHERE descripteur = ?",
                        (d.debut_s, d.duree_s, r[0]))
                    break
            self._db.execute("PRAGMA user_version=2")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")
        log.info("buffer : schéma 1 migré vers 2")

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
                " octets, sha256, priorite, ordre, etat, raison, produit, inscrit, debut_s,"
                " duree_s) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cle_du_nom(nom) if d is None else d.cle, nom,
                 *((d.type, d.video, d.numero, d.variante, d.fichier, d.octets, d.sha256)
                   if d is not None else (None,) * 7),
                 prio, ordre, etat, raison, d.produit if d is not None else None, utc_now(),
                 d.debut_s if d is not None else None, d.duree_s if d is not None else None),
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

    # Paliers et originaux (S2-3)

    def inscrire_originaux(self) -> int:
        """Indexe les descripteurs de originaux/ encore inconnus ; renvoie leur nombre."""
        dossier = self.racine / ORIGINAUX
        if not dossier.is_dir():
            return 0
        inscrits = 0
        for chemin in sorted(dossier.glob("*.json")):
            nom = chemin.name
            if nom in self._originaux_connus:
                continue
            try:
                d = Descripteur.model_validate_json(chemin.read_bytes())
            except FileNotFoundError:
                continue
            except (ValidationError, ValueError) as e:
                self._originaux_connus.add(nom)  # signalé une fois ; il ne protège rien
                log.error("descripteur d'original illisible", extra={"descripteur": nom,
                                                                    "erreur": str(e)})
                continue
            if d.type != "original" or d.debut_s is None or d.duree_s is None:
                self._originaux_connus.add(nom)
                log.error("descripteur d'original incomplet", extra={"event": d.cle})
                continue
            with self._transaction():
                self._db.execute(
                    "INSERT INTO originaux (descripteur, cle, video, numero, fichier, octets,"
                    " debut_s, duree_s, inscrit) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (nom, d.cle, d.video, d.numero, d.fichier, d.octets, d.debut_s, d.duree_s,
                     utc_now()))
            self._originaux_connus.add(nom)
            inscrits += 1
        return inscrits

    def morceaux(self, video: str, debut_s: float, fin_s: float) -> list[sqlite3.Row] | None:
        """Morceaux gardés de l'original qui couvrent [debut_s, fin_s) sans trou, dans l'ordre ;
        None si l'intervalle n'est pas entièrement couvert (ou si un fichier manque)."""
        lignes = self._db.execute(
            "SELECT * FROM originaux WHERE video = ? AND etat = 'garde'"
            " AND debut_s < ? AND debut_s + duree_s > ? ORDER BY debut_s",
            (video, fin_s - TOLERANCE_S, debut_s + TOLERANCE_S)).fetchall()
        position = debut_s
        for r in lignes:
            if r["debut_s"] > position + TOLERANCE_S or not (self.racine / r["fichier"]).is_file():
                return None
            position = max(position, r["debut_s"] + r["duree_s"])
        return lignes if lignes and position >= fin_s - TOLERANCE_S else None

    def a_differer(self, variantes: tuple[str, ...], exclus: set[str]) -> list[sqlite3.Row]:
        """Segments et blocs audio en attente de ces variantes, hors envois en cours ; et ceux
        déjà différés dont le fichier est encore là (leur original est peut-être arrivé depuis)."""
        if not variantes:
            return []
        lignes = self._db.execute(
            "SELECT * FROM elements WHERE type IN ('segment', 'audio')"
            " AND etat IN ('en_attente', 'differe')"
            " ORDER BY video, numero").fetchall()
        return [r for r in lignes if r["variante"] in variantes and r["descripteur"] not in exclus
                and (r["etat"] == "en_attente" or (self.racine / r["fichier"]).is_file())]

    def differer(self, nom: str, supprimer_fichier: bool) -> None:
        """Le segment n'est plus envoyé pour l'instant ; son fichier est supprimé s'il peut être
        refait depuis l'original. Base d'abord : un arrêt entre les deux laisse un fichier en
        trop, jamais un élément en attente sans fichier."""
        r = self.ligne(nom)
        with self._transaction():
            self._db.execute(
                "UPDATE elements SET etat = 'differe', differe = ?, prochain_essai = 0"
                " WHERE descripteur = ?", (utc_now(), nom))
        if supprimer_fichier and r is not None:
            (self.racine / r["fichier"]).unlink(missing_ok=True)

    def differes(self) -> list[sqlite3.Row]:
        """Segments différés, dans l'ordre du rattrapage : vidéo, 360p avant 480p, plus ancien
        d'abord, et prêts (délai d'un essai raté écoulé)."""
        return self._db.execute(
            "SELECT * FROM elements WHERE etat = 'differe' AND prochain_essai <= ?"
            " ORDER BY video, priorite, numero", (time.time(),)).fetchall()

    def reprendre(self, nom: str, octets: int, empreinte: str) -> None:
        """Segment différé de nouveau prêt (fichier intact ou refait) : retour dans la file."""
        with self._transaction():
            self._db.execute(
                "UPDATE elements SET etat = 'en_attente', octets = ?, sha256 = ?,"
                " prochain_essai = 0, essais = 0 WHERE descripteur = ? AND etat = 'differe'",
                (octets, empreinte, nom))

    def rattrapage_rate(self, nom: str, erreur: str, delai_s: float) -> int:
        """Réencodage raté : nouvel essai plus tard ; renvoie le nombre d'échecs."""
        with self._transaction():
            self._db.execute(
                "UPDATE elements SET essais = essais + 1, prochain_essai = ?,"
                " derniere_erreur = ? WHERE descripteur = ?",
                (time.time() + delai_s, erreur[:500], nom))
        return self.ligne(nom)["essais"]

    def octets_originaux(self) -> int:
        return self._db.execute(
            "SELECT coalesce(sum(octets), 0) FROM originaux WHERE etat = 'garde'").fetchone()[0]

    def originaux_supprimables(self) -> list[sqlite3.Row]:
        """Morceaux gardés dont toutes les versions sont définitives, les plus anciens d'abord.

        Un morceau reste protégé (D4) tant qu'un segment 360p ou 480p qui le chevauche n'est pas
        définitif (en attente ou différé), ou tant qu'un segment de chaque variante n'atteint pas
        sa fin (les segments qui le couvrent ne sont pas encore tous connus).
        """
        return self._db.execute(
            "SELECT o.* FROM originaux o WHERE o.etat = 'garde'"
            " AND NOT EXISTS (SELECT 1 FROM elements e WHERE e.video = o.video"
            "   AND e.type = 'segment' AND e.variante IN ('360p', '480p')"
            "   AND e.etat NOT IN ('confirme', 'refuse', 'perdu')"  # = DEFINITIFS
            "   AND e.debut_s < o.debut_s + o.duree_s AND e.debut_s + e.duree_s > o.debut_s)"
            " AND (SELECT count(DISTINCT e.variante) FROM elements e WHERE e.video = o.video"
            "   AND e.type = 'segment' AND e.variante IN ('360p', '480p')"
            "   AND e.debut_s + e.duree_s >= o.debut_s + o.duree_s - ?) = 2"
            " ORDER BY o.inscrit, o.video, o.numero", (TOLERANCE_S,)).fetchall()

    def supprimer_original(self, nom: str) -> None:
        """Supprime le fichier d'un morceau ; son descripteur reste (le découpeur ne le
        republie pas). Base d'abord : un arrêt entre les deux laisse un fichier en trop."""
        r = self._db.execute("SELECT fichier FROM originaux WHERE descripteur = ?",
                             (nom,)).fetchone()
        with self._transaction():
            self._db.execute("UPDATE originaux SET etat = 'supprime', supprime = ?"
                             " WHERE descripteur = ?", (utc_now(), nom))
        if r is not None:
            (self.racine / r["fichier"]).unlink(missing_ok=True)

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
                 "inscrits": 0, "en_attente": 0, "differes": 0}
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
        self.inscrire_originaux()
        for r in self._db.execute("SELECT * FROM elements WHERE etat = 'differe'").fetchall():
            if not self._differe_recuperable(r):
                self.perdre(r["descripteur"], ORIGINAL_ABSENT, "vérification au redémarrage")
                bilan["perdus"] += 1
                log.error("segment différé irrécupérable", extra={
                    "event": cle_du_nom(r["descripteur"]), "raison": ORIGINAL_ABSENT})
        with self._transaction():
            self._db.execute("UPDATE elements SET prochain_essai = 0"
                             " WHERE etat IN ('en_attente', 'differe')")
        bilan["inscrits"] = self.inscrire_nouveaux()
        bilan["en_attente"] = self.backlog()[0]
        bilan["differes"] = self.etats().get("differe", 0)
        log.info("buffer vérifié", extra={**bilan, "pertes": self.pertes()})
        return bilan

    def _differe_recuperable(self, r: sqlite3.Row) -> bool:
        """Un segment différé peut encore partir : son fichier est intact (celui d'origine, ou
        celui refait par le rattrapage juste avant l'arrêt), ou l'original le couvre."""
        chemin = self.racine / r["fichier"]
        if chemin.is_file():
            empreinte = sha256(chemin)
            if empreinte == r["sha256"]:
                return True
            try:  # refait, descripteur réécrit, base pas encore à jour : la base suit
                d = Descripteur.model_validate_json((self.a_envoyer / r["descripteur"])
                                                    .read_bytes())
            except (OSError, ValidationError, ValueError):
                d = None
            if d is not None and d.sha256 == empreinte:
                with self._transaction():
                    self._db.execute("UPDATE elements SET sha256 = ?, octets = ?"
                                     " WHERE descripteur = ?", (d.sha256, d.octets,
                                                                r["descripteur"]))
                return True
            chemin.unlink()  # fichier à moitié refait : le rattrapage le refera
        if r["type"] != "segment":
            return False  # l'audio ne se refait pas depuis l'original : son fichier est gardé
        return (r["debut_s"] is not None and r["duree_s"] is not None
                and self.morceaux(r["video"], r["debut_s"], r["debut_s"] + r["duree_s"])
                is not None)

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


def nouvelles_videos_refusees(racine: Path) -> bool:
    """Vrai si l'espace des originaux est plein de morceaux protégés (D4 : refus visible)."""
    try:
        return bool(json.loads((racine / ETAT_BUFFER).read_text()).get("refus_nouvelles_videos"))
    except (OSError, ValueError, AttributeError):
        return False

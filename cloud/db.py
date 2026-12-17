"""Base PostgreSQL du Cloud : migrations numérotées et réserve de connexions.

Une migration est un fichier SQL `cloud/migrations/NNNN_description.sql` qui fait passer la
base d'une version à la suivante. Chacune est appliquée une seule fois, dans une transaction
(PostgreSQL annule aussi les créations de tables en cas d'erreur) et inscrite dans la table
`schema_migrations` avec son empreinte : modifier une migration déjà appliquée est refusé,
il faut en écrire une nouvelle.

Un verrou consultatif PostgreSQL (« advisory lock », un verrou nommé par un entier) empêche
deux instances du Cloud qui démarrent en même temps d'appliquer la même migration.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DOSSIER_MIGRATIONS = Path(__file__).parent / "migrations"
_NOM = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
# Identifiant arbitraire du verrou des migrations (le même pour toutes les instances).
VERROU_MIGRATIONS = 4_721_001

log = logging.getLogger("cloud.db")


@dataclass(frozen=True)
class Migration:
    numero: int
    nom: str
    sql: str

    @property
    def empreinte(self) -> str:
        return hashlib.sha256(self.sql.encode()).hexdigest()


def lire_migrations(dossier: Path = DOSSIER_MIGRATIONS) -> list[Migration]:
    """Migrations du dossier, numérotées 1, 2, 3… sans trou ni doublon."""
    migrations = []
    for chemin in sorted(dossier.glob("*.sql")):
        correspondance = _NOM.match(chemin.name)
        if not correspondance:
            raise ValueError(f"nom de migration invalide : {chemin.name}")
        migrations.append(Migration(int(correspondance[1]), chemin.name, chemin.read_text()))
    attendus = list(range(1, len(migrations) + 1))
    if [m.numero for m in migrations] != attendus:
        raise ValueError(f"migrations non numérotées 1..n : {[m.nom for m in migrations]}")
    return migrations


def migrer(conninfo: str, dossier: Path = DOSSIER_MIGRATIONS) -> list[str]:
    """Applique les migrations manquantes ; rend les noms de celles appliquées."""
    migrations = lire_migrations(dossier)
    appliquees: list[str] = []
    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (VERROU_MIGRATIONS,))
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " numero integer PRIMARY KEY, nom text NOT NULL, empreinte text NOT NULL,"
                " appliquee timestamptz NOT NULL DEFAULT now())"
            )
            deja = {
                numero: (nom, empreinte)
                for numero, nom, empreinte in conn.execute(
                    "SELECT numero, nom, empreinte FROM schema_migrations"
                )
            }
            for migration in migrations:
                if migration.numero in deja:
                    if deja[migration.numero][1] != migration.empreinte:
                        raise RuntimeError(
                            f"migration {migration.nom} modifiée après avoir été appliquée"
                        )
                    continue
                with conn.transaction():
                    conn.execute(migration.sql.encode())  # sans paramètres : plusieurs ordres
                    conn.execute(
                        "INSERT INTO schema_migrations (numero, nom, empreinte)"
                        " VALUES (%s, %s, %s)",
                        (migration.numero, migration.nom, migration.empreinte),
                    )
                log.info("migration appliquée", extra={"migration": migration.nom})
                appliquees.append(migration.nom)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (VERROU_MIGRATIONS,))
    return appliquees


def migrer_avec_attente(conninfo: str, delai_s: float = 60.0, pause_s: float = 2.0) -> list[str]:
    """Comme `migrer`, en réessayant tant que la base ne répond pas (démarrage simultané)."""
    limite = time.monotonic() + delai_s
    while True:
        try:
            return migrer(conninfo)
        except psycopg.OperationalError as exc:
            if time.monotonic() >= limite:
                raise
            log.warning("base injoignable, nouvel essai", extra={"erreur": type(exc).__name__})
            time.sleep(pause_s)


def ouvrir_reserve(conninfo: str, taille_max: int) -> ConnectionPool:
    """Réserve de connexions (« pool ») : quelques connexions gardées ouvertes et partagées
    entre les requêtes, au lieu d'en ouvrir une par requête."""
    reserve = ConnectionPool(conninfo, min_size=1, max_size=taille_max, open=False,
                             kwargs={"row_factory": dict_row})  # lignes en dictionnaires
    reserve.open(wait=False)  # le service démarre même si la base n'est pas encore prête
    return reserve

"""File de travaux du Cloud dans PostgreSQL (D11, S3-1) : table `travaux` (migration 0002).

Principe :
- `enfiler` ajoute un travail, une seule fois par (type, clé) : un PUT rejoué n'en crée pas
  un deuxième.
- `prendre` choisit le prochain travail avec `FOR UPDATE SKIP LOCKED` : deux workers qui
  prennent en même temps sautent la ligne que l'autre verrouille et ne prennent jamais le
  même travail. Le travail pris reçoit une échéance (durée limite).
- `liberer_expires` remet en file les travaux dont l'échéance est dépassée (worker tué ou
  bloqué), ou les marque en échec après le nombre maximal de prises.
- `terminer` et `echouer` rendent le résultat. Le nombre de prises (`tentatives`) sert de
  jeton : si le travail a été repris par un autre worker entre-temps, le résultat du
  premier est ignoré.

Un travail peut donc être exécuté plus d'une fois (worker tué juste avant de rendre son
résultat) : les traitements doivent être idempotents (écrire par la clé, comme F4).

Chaque fonction reçoit une connexion psycopg (lignes en dict) ; la transaction est validée
par l'appelant (`with reserve.connection() as conn:`), ce qui libère aussitôt le verrou.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from psycopg import Connection
from psycopg.types.json import Jsonb

Etat = Literal["en_attente", "en_cours", "fait", "echec"]


@dataclass(frozen=True)
class Travail:
    """Un travail pris par un worker."""

    id: int
    type: str
    cle: str
    video_id: int | None
    donnees: dict[str, Any]
    tentatives: int  # jeton de la prise en cours
    max_tentatives: int
    echeance: datetime
    worker: str
    # Temps passé disponible dans la file avant cette prise (métrique d'attente, D8).
    attente_s: float = 0.0


def enfiler(conn: Connection, type_: str, cle: str, *, donnees: dict[str, Any] | None = None,
            video_id: int | None = None, priorite: int = 0,
            max_tentatives: int = 3) -> int | None:
    """Ajoute un travail ; renvoie son id, ou None s'il existait déjà (même type et clé)."""
    ligne = conn.execute(
        "INSERT INTO travaux (type, cle, video_id, donnees, priorite, max_tentatives)"
        " VALUES (%(type)s, %(cle)s, %(video_id)s, %(donnees)s, %(priorite)s, %(max)s)"
        " ON CONFLICT (type, cle) DO NOTHING RETURNING id",
        {"type": type_, "cle": cle, "video_id": video_id, "donnees": Jsonb(donnees or {}),
         "priorite": priorite, "max": max_tentatives},
    ).fetchone()
    return None if ligne is None else ligne["id"]


_PRENDRE = """
UPDATE travaux t
   SET etat = 'en_cours', tentatives = t.tentatives + 1, pris = now(),
       echeance = now() + make_interval(secs => %(duree)s), worker = %(worker)s
  FROM (SELECT id FROM travaux
         WHERE etat = 'en_attente' AND type = ANY(%(types)s) AND disponible <= now()
         ORDER BY priorite DESC, disponible, id
         LIMIT 1
           FOR UPDATE SKIP LOCKED) choisi
 WHERE t.id = choisi.id
RETURNING t.id, t.type, t.cle, t.video_id, t.donnees, t.tentatives, t.max_tentatives,
          t.echeance, t.worker,
          greatest(extract(epoch FROM t.pris - t.disponible), 0)::float8 AS attente_s
"""


def prendre(conn: Connection, types: list[str], worker: str,
            duree_limite_s: float) -> Travail | None:
    """Prend le prochain travail disponible d'un des types donnés, ou None si la file est vide."""
    if not types:
        return None
    ligne = conn.execute(
        _PRENDRE, {"types": types, "worker": worker, "duree": float(duree_limite_s)}
    ).fetchone()
    return None if ligne is None else Travail(**ligne)


# Fin d'une prise sans succès : remis en file, ou en échec si toutes les prises sont usées.
_ETAT_APRES_ECHEC = "CASE WHEN tentatives >= max_tentatives THEN 'echec' ELSE 'en_attente' END"
_FINI_APRES_ECHEC = "CASE WHEN tentatives >= max_tentatives THEN now() END"

_LIBERER = f"""
UPDATE travaux t
   SET etat = {_ETAT_APRES_ECHEC}, fini = {_FINI_APRES_ECHEC}, echeance = NULL,
       derniere_erreur = 'durée limite dépassée (worker ' || coalesce(t.worker, '?') || ')'
  FROM (SELECT id FROM travaux
         WHERE etat = 'en_cours' AND echeance < now()
           FOR UPDATE SKIP LOCKED) expire
 WHERE t.id = expire.id
RETURNING t.id, t.type, t.cle, t.video_id, t.etat, t.tentatives, t.worker
"""  # noqa: S608  (fragments SQL constants, aucune valeur venue de l'extérieur)


def liberer_expires(conn: Connection) -> list[dict[str, Any]]:
    """Traite les travaux en cours dont l'échéance est dépassée ; renvoie les lignes changées."""
    return conn.execute(_LIBERER).fetchall()


def terminer(conn: Connection, travail: Travail, resultat: dict[str, Any] | None = None) -> bool:
    """Marque le travail fait ; False si un autre worker l'a repris entre-temps (résultat ignoré).

    Accepté aussi après l'échéance tant que personne ne l'a repris : le travail est fait, inutile
    de le refaire.
    """
    ligne = conn.execute(
        "UPDATE travaux SET etat = 'fait', fini = now(), echeance = NULL, resultat = %(resultat)s,"
        " derniere_erreur = NULL"
        " WHERE id = %(id)s AND tentatives = %(jeton)s AND etat <> 'fait' RETURNING id",
        {"id": travail.id, "jeton": travail.tentatives,
         "resultat": None if resultat is None else Jsonb(resultat)},
    ).fetchone()
    return ligne is not None


_ECHOUER = f"""
UPDATE travaux
   SET etat = {_ETAT_APRES_ECHEC}, fini = {_FINI_APRES_ECHEC}, echeance = NULL,
       disponible = now() + make_interval(secs => %(attente)s), derniere_erreur = %(erreur)s
 WHERE id = %(id)s AND tentatives = %(jeton)s AND etat = 'en_cours'
RETURNING etat
"""  # noqa: S608  (fragments SQL constants)


def echouer(conn: Connection, travail: Travail, erreur: str, *,
            attente_s: float) -> Etat | None:
    """Rend un échec : remis en file après `attente_s`, ou en échec définitif.

    Renvoie le nouvel état, ou None si le travail n'est plus à ce worker.
    """
    ligne = conn.execute(
        _ECHOUER, {"id": travail.id, "jeton": travail.tentatives, "erreur": erreur[:2000],
                   "attente": float(attente_s)},
    ).fetchone()
    return None if ligne is None else ligne["etat"]


def attente_apres_echec(tentatives: int, *, base_s: float = 30.0,
                        plafond_s: float = 600.0) -> float:
    """Délai avant de reprendre un travail échoué : double à chaque prise, plafonné."""
    return min(base_s * 2 ** max(tentatives - 1, 0), plafond_s)


def compter(conn: Connection) -> dict[tuple[str, str], int]:
    """Nombre de travaux par (type, état), pour les journaux et les métriques (D8)."""
    lignes = conn.execute(
        "SELECT type, etat, count(*) AS n FROM travaux GROUP BY type, etat"
    ).fetchall()
    return {(lg["type"], lg["etat"]): lg["n"] for lg in lignes}

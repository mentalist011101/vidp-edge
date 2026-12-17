"""Migrations numérotées du Cloud (cloud/db.py)."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from cloud.db import DOSSIER_MIGRATIONS, lire_migrations, migrer


def test_migrations_du_depot_numerotees() -> None:
    migrations = lire_migrations()
    assert migrations[0].nom == "0001_initial.sql"


@pytest.mark.parametrize("noms", [["0001_a.sql", "0003_b.sql"], ["0001_a.sql", "1_b.sql"],
                                  ["0002_a.sql"]])
def test_numerotation_invalide_refusee(tmp_path: Path, noms: list[str]) -> None:
    for nom in noms:
        (tmp_path / nom).write_text("SELECT 1;")
    with pytest.raises(ValueError):
        lire_migrations(tmp_path)


def test_migrer_une_seule_fois(base_vierge: str) -> None:
    assert migrer(base_vierge) == [m.nom for m in lire_migrations()]
    assert migrer(base_vierge) == []
    with psycopg.connect(base_vierge) as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")}
    assert {"videos", "segments", "sous_titres", "schema_migrations"} <= tables


def test_migration_modifiee_refusee(base_vierge: str, tmp_path: Path) -> None:
    copie = tmp_path / "0001_initial.sql"
    copie.write_text((DOSSIER_MIGRATIONS / "0001_initial.sql").read_text())
    migrer(base_vierge, tmp_path)
    copie.write_text(copie.read_text() + "\n-- modifiée\n")
    with pytest.raises(RuntimeError, match="modifiée"):
        migrer(base_vierge, tmp_path)


def test_migration_en_erreur_annulee(base_vierge: str, tmp_path: Path) -> None:
    """Une migration qui échoue ne laisse ni table à moitié créée ni inscription."""
    (tmp_path / "0001_casse.sql").write_text("CREATE TABLE t (x int); SELECT * FROM absente;")
    with pytest.raises(psycopg.errors.UndefinedTable):
        migrer(base_vierge, tmp_path)
    with psycopg.connect(base_vierge) as conn:
        assert conn.execute("SELECT to_regclass('t')").fetchone() == (None,)
        assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone() == (0,)

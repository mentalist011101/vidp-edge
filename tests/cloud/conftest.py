"""Fixtures des tests du Cloud qui ont besoin de PostgreSQL.

Base de test : `CLOUD_TEST_DATABASE_URL` (CI : service postgres du job ; en local, par
exemple `docker run -d -p 5432:5432 -e POSTGRES_USER=vidp -e POSTGRES_DB=vidp
-e POSTGRES_HOST_AUTH_METHOD=trust postgres:17.12-alpine` puis
`CLOUD_TEST_DATABASE_URL=postgresql://vidp@localhost:5432/vidp`). Sans cette variable, ces
tests sont sautés avec un message ; si elle est définie mais que la base ne répond pas, ils
échouent.

Chaque session crée ses propres bases temporaires (`vidp_test_…`) et les supprime à la fin :
la base désignée par la variable ne sert qu'à les créer.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from cloud.app import create_app
from cloud.db import migrer
from cloud.settings import CloudSettings

URL_ADMIN = os.environ.get("CLOUD_TEST_DATABASE_URL")


def _exiger_base() -> str:
    if not URL_ADMIN:
        pytest.skip("CLOUD_TEST_DATABASE_URL non définie : tests PostgreSQL sautés")
    return URL_ADMIN


@pytest.fixture(scope="session")
def fabrique_bases() -> Iterator:
    """Crée des bases vides à la demande ; toutes supprimées en fin de session."""
    admin = _exiger_base()
    creees: list[str] = []

    def creer() -> str:
        nom = f"vidp_test_{uuid.uuid4().hex[:12]}"
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nom)))
        creees.append(nom)
        return make_conninfo(admin, dbname=nom)

    yield creer
    with psycopg.connect(admin, autocommit=True) as conn:
        for nom in creees:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)")
                         .format(sql.Identifier(nom)))


@pytest.fixture
def base_vierge(fabrique_bases) -> str:
    """Une base vide, sans aucune table."""
    return fabrique_bases()


@pytest.fixture(scope="session")
def base_migree(fabrique_bases) -> str:
    """Une base au dernier schéma, partagée par la session."""
    url = fabrique_bases()
    migrer(url)
    return url


@pytest.fixture
def base(base_migree: str) -> str:
    """La base migrée, vidée avant chaque test."""
    with psycopg.connect(base_migree, autocommit=True) as conn:
        conn.execute(
            "TRUNCATE videos, segments, sous_titres, recus, travaux RESTART IDENTITY CASCADE"
        )
    return base_migree


@pytest.fixture
def media(tmp_path: Path) -> Path:
    return tmp_path / "media"


@pytest.fixture
def travail(tmp_path: Path) -> Path:
    """Volume de travail du Cloud (blocs audio et morceaux de l'original reçus)."""
    return tmp_path / "travail"


@pytest.fixture
def client(base: str, media: Path, travail: Path) -> Iterator[TestClient]:
    """Client HTTP de l'application, avec la réserve de connexions ouverte."""
    settings = CloudSettings(database_url=base, media_dir=media, travail_dir=travail,
                             max_segment_octets=100_000)
    with TestClient(create_app(settings)) as c:
        yield c

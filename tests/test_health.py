"""/healthz et /readyz de chaque service (critère de fin de S0-5)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import cloud.app
from cloud.app import create_app as create_cloud
from cloud.settings import CloudSettings
from common.health import Readiness
from edge.app import create_app as create_edge
from edge.settings import EdgeSettings


def edge_client(buffer_dir: Path) -> TestClient:
    return TestClient(create_edge(EdgeSettings(node_id="edge-test", buffer_dir=buffer_dir)))


def test_edge_healthz_always_ok(tmp_path: Path) -> None:
    response = edge_client(tmp_path / "absent").get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_edge_ready_when_buffer_writable(tmp_path: Path) -> None:
    response = edge_client(tmp_path).get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_edge_not_ready_without_buffer(tmp_path: Path) -> None:
    response = edge_client(tmp_path / "absent").get("/readyz")
    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"


def test_cloud_healthz_always_ok() -> None:
    response = TestClient(create_cloud(CloudSettings(database_url=None))).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_cloud_not_ready_without_database_url() -> None:
    response = TestClient(create_cloud(CloudSettings(database_url=None))).get("/readyz")
    assert response.status_code == 503
    assert "CLOUD_DATABASE_URL" in response.json()["detail"]


def test_cloud_not_ready_when_database_unreachable() -> None:
    # Port fermé sur la machine locale : la connexion échoue vite.
    settings = CloudSettings(database_url="postgresql://vidp@127.0.0.1:1/vidp", db_timeout_s=1)
    response = TestClient(create_cloud(settings)).get("/readyz")
    assert response.status_code == 503
    assert "injoignable" in response.json()["detail"]


def test_cloud_ready_when_database_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cloud.app, "database_ready", lambda _s: Readiness(True, "base joignable"))
    response = TestClient(create_cloud(CloudSettings(database_url="postgresql://x"))).get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_settings_come_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EDGE_NODE_ID", "edge-b")
    monkeypatch.setenv("EDGE_HTTP_PORT", "9001")
    settings = EdgeSettings()
    assert (settings.node_id, settings.http_port) == ("edge-b", 9001)

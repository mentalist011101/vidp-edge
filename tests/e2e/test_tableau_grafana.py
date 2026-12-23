"""Tableau de bord de la démo (S4-5) dans un vrai Grafana, avec un vrai Prometheus et un vrai Loki.

Grafana démarre avec le provisionnement du dépôt. On vérifie que le tableau est chargé, que les
deux sources de données répondent, et que chaque requête du tableau est acceptée par Prometheus ou
Loki (une faute de syntaxe PromQL ou LogQL laisse sinon un panneau vide en pleine démo). Les
données sont vides : ce n'est pas une mesure, rien n'est chronométré.

    VIDP_E2E=1 uv run pytest tests/e2e/test_tableau_grafana.py -v
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
import yaml

RACINE = Path(__file__).resolve().parents[2]
OBS = RACINE / "observability"
COMPOSE = yaml.safe_load((RACINE / "docker-compose.dev.yml").read_text(encoding="utf-8"))
IMAGES = {s: COMPOSE["services"][s]["image"] for s in ("grafana", "prometheus", "loki")}
DELAI_S = 120.0

pytestmark = pytest.mark.skipif(
    os.environ.get("VIDP_E2E") != "1" or shutil.which("docker") is None,
    reason="VIDP_E2E=1 et Docker requis")


def docker(*args: str) -> str:
    sortie = subprocess.run(["docker", *args], capture_output=True, text=True,  # noqa: S603, S607
                            check=False)
    if sortie.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)} : {sortie.stderr.strip()}")
    return sortie.stdout.strip()


def attendre(condition: Callable[[], bool], quoi: str) -> None:
    fin = time.monotonic() + DELAI_S
    while time.monotonic() < fin:
        if condition():
            return
        time.sleep(2)
    raise AssertionError(f"délai dépassé : {quoi}")


class Grafana:
    def __init__(self, url: str) -> None:
        self.url = url
        jeton = base64.b64encode(b"admin:admin").decode()
        self.entetes = {"Authorization": f"Basic {jeton}", "Content-Type": "application/json"}

    def appel(self, chemin: str, corps: dict | None = None) -> tuple[int, dict]:
        donnees = json.dumps(corps).encode() if corps is not None else None
        requete = urllib.request.Request(  # noqa: S310
            self.url + chemin, data=donnees, headers=self.entetes)
        try:
            with urllib.request.urlopen(requete, timeout=15) as r:  # noqa: S310
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            return 0, {}


@pytest.fixture(scope="module")
def grafana() -> Iterator[Grafana]:
    nom = f"vidp-grafana-{uuid.uuid4().hex[:8]}"
    docker("network", "create", nom)
    try:
        docker("run", "-d", "--name", f"{nom}-prometheus", "--network", nom,
               "--network-alias", "prometheus",
               "-v", f"{OBS / 'prometheus' / 'observation.yml'}:/etc/prometheus/observation.yml:ro",
               "-v", f"{OBS / 'prometheus' / 'regles.yml'}:/etc/prometheus/regles.yml:ro",
               IMAGES["prometheus"], "--config.file=/etc/prometheus/observation.yml")
        docker("run", "-d", "--name", f"{nom}-loki", "--network", nom, "--network-alias", "loki",
               "--tmpfs", "/loki:uid=10001",
               "-v", f"{OBS / 'loki' / 'loki.yml'}:/etc/loki/loki.yml:ro",
               IMAGES["loki"], "-config.file=/etc/loki/loki.yml")
        docker("run", "-d", "--name", f"{nom}-grafana", "--network", nom,
               "-p", "127.0.0.1::3000",
               "-e", "VIDP_PROMETHEUS_URL=http://prometheus:9090",
               "-e", "VIDP_LOKI_URL=http://loki:3100",
               "-v", f"{OBS / 'grafana' / 'provisionnement'}:/etc/grafana/provisioning:ro",
               "-v", f"{OBS / 'grafana' / 'tableaux'}:/var/lib/grafana/tableaux:ro",
               IMAGES["grafana"])
        port = docker("port", f"{nom}-grafana", "3000/tcp").splitlines()[0].rsplit(":", 1)[1]
        g = Grafana(f"http://127.0.0.1:{port}")
        attendre(lambda: g.appel("/api/health")[0] == 200, "Grafana prêt")
        yield g
    finally:
        for service in ("grafana", "loki", "prometheus"):
            subprocess.run(["docker", "logs", "--tail", "20", f"{nom}-{service}"],  # noqa: S603, S607
                           check=False)
            subprocess.run(["docker", "rm", "-f", f"{nom}-{service}"],  # noqa: S603, S607
                           capture_output=True, check=False)
        subprocess.run(["docker", "network", "rm", nom],  # noqa: S603, S607
                       capture_output=True, check=False)


def tableau(g: Grafana) -> dict:
    statut, corps = g.appel("/api/dashboards/uid/vidp-demo")
    assert statut == 200, corps
    return corps["dashboard"]


def test_tableau_provisionne(grafana: Grafana) -> None:
    t = tableau(grafana)
    assert t["title"] == "VidP-Edge — démo"
    assert len([p for p in t["panels"] if p["type"] != "row"]) >= 15


def test_sources_de_donnees_joignables(grafana: Grafana) -> None:
    for uid in ("prometheus", "loki"):
        attendre(lambda uid=uid: grafana.appel(f"/api/datasources/uid/{uid}/health")[0] == 200,
                 f"source {uid} joignable")


def test_chaque_requete_est_acceptee(grafana: Grafana) -> None:
    """Chaque requête du tableau passe par Grafana jusqu'à Prometheus ou Loki, sans erreur."""
    t = tableau(grafana)
    erreurs = []
    for panneau in (p for p in t["panels"] if p["type"] != "row"):
        for cible in panneau["targets"]:
            expr = cible["expr"].replace("$noeud", "edge-.*")
            requete = {"from": "now-5m", "to": "now", "queries": [{
                "refId": "A", "datasource": cible["datasource"], "expr": expr,
                "intervalMs": 15000, "maxDataPoints": 100,
                **({"queryType": "range"} if cible["datasource"]["uid"] == "loki" else {})}]}
            statut, corps = grafana.appel("/api/ds/query", requete)
            resultat = corps.get("results", {}).get("A", {})
            if statut != 200 or resultat.get("error"):
                erreurs.append(f"{panneau['title']} : {statut} {resultat.get('error') or corps}")
    assert not erreurs, "\n".join(erreurs)

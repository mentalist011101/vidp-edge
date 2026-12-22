"""Configuration de l'observation (S4-2 a) : agents Prometheus des Edge et Compose concordent."""

from __future__ import annotations

from pathlib import Path

import pytest

# PyYAML vient avec faster-whisper (groupe edge) ; sans lui, ces tests sont sautés.
yaml = pytest.importorskip("yaml")

RACINE = Path(__file__).resolve().parents[1]
PROM = RACINE / "observability" / "prometheus"
COMPOSE = yaml.safe_load((RACINE / "docker-compose.dev.yml").read_text())
SERVICES = COMPOSE["services"]


def cibles(config: dict) -> list[str]:
    return [cible for job in config["scrape_configs"] for groupe in job["static_configs"]
            for cible in groupe["targets"]]


@pytest.mark.parametrize("node", ["edge-a", "edge-b"])
def test_agent_de_chaque_edge(node: str) -> None:
    lettre = node[-1]
    service = SERVICES[f"prometheus-agent-{lettre}"]
    assert "--agent" in service["command"]
    montage = service["volumes"][0].split(":")
    assert montage[0] == f"./observability/prometheus/agent-{node}.yml"
    config = yaml.safe_load((RACINE / montage[0]).read_text())
    assert config["global"]["external_labels"]["node"] == node
    assert f"{node}:8000" in cibles(config)
    for cible in cibles(config):
        assert cible.split(":")[0] in SERVICES, cible
    (envoi,) = config["remote_write"]
    assert envoi["url"] == "http://prometheus:9090/api/v1/write"
    assert envoi["queue_config"]["max_shards"] == 1  # débit d'envoi limité (D8)


def test_machine_et_conteneurs_collectes_une_seule_fois() -> None:
    """En développement, une seule machine : node_exporter et cAdvisor par un seul agent."""
    toutes = [c for f in PROM.glob("agent-*.yml") for c in cibles(yaml.safe_load(f.read_text()))]
    assert toutes.count("node-exporter:9100") == 1
    assert toutes.count("cadvisor:8080") == 1
    assert toutes.count("ebpf-exporter:9435") == 1


def test_prometheus_d_observation() -> None:
    service = SERVICES["prometheus"]
    assert "--web.enable-remote-write-receiver" in service["command"]
    config = yaml.safe_load((PROM / "observation.yml").read_text())
    assert {"cloud:8000", "cloud-worker:8000"} <= set(cibles(config))


def test_observation_hors_du_demarrage_par_defaut() -> None:
    """Profil « observation » : le système et le test de bout en bout démarrent sans."""
    for nom in ("prometheus", "prometheus-agent-a", "prometheus-agent-b", "node-exporter",
                "cadvisor", "ebpf-exporter"):
        assert SERVICES[nom]["profiles"] == ["observation"], nom


def test_exporteur_ebpf_isole() -> None:
    """D9 : seul ce conteneur est privilégié ; il nomme les nœuds du Compose."""
    service = SERVICES["ebpf-exporter"]
    assert service["privileged"] is True
    noeuds = service["environment"]["EBPF_NOEUDS"].split(",")
    assert set(noeuds) <= set(SERVICES)
    systeme = ("edge-a", "edge-b", "cloud", "cloud-worker", "postgres")
    assert not any(SERVICES[nom].get("privileged") for nom in systeme)

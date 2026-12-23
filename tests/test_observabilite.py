"""Configuration de l'observation (S4-2 a) : agents Prometheus des Edge et Compose concordent."""

from __future__ import annotations

import shutil
import subprocess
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
    hotes = {h.split(":")[0] for h in service.get("extra_hosts", [])}
    for cible in cibles(config):
        assert cible.split(":")[0] in set(SERVICES) | hotes, cible
    (envoi,) = config["remote_write"]
    assert envoi["url"] == "http://prometheus:9090/api/v1/write"
    assert envoi["queue_config"]["max_shards"] == 1  # débit d'envoi limité (D8)


def test_machine_et_conteneurs_collectes_une_seule_fois() -> None:
    """En développement, une seule machine : node_exporter et cAdvisor par un seul agent."""
    toutes = [c for f in PROM.glob("agent-*.yml") for c in cibles(yaml.safe_load(f.read_text()))]
    assert toutes.count("node-exporter:9100") == 1
    assert toutes.count("cadvisor:8080") == 1
    assert toutes.count("ebpf-exporter:9435") == 1
    assert toutes.count("host.docker.internal:9123") == 1  # chrony_exporter


def test_prometheus_d_observation() -> None:
    service = SERVICES["prometheus"]
    assert "--web.enable-remote-write-receiver" in service["command"]
    config = yaml.safe_load((PROM / "observation.yml").read_text())
    assert {"cloud:8000", "cloud-worker:8000"} <= set(cibles(config))


def test_observation_hors_du_demarrage_par_defaut() -> None:
    """Profil « observation » : le système et le test de bout en bout démarrent sans."""
    for nom in ("prometheus", "prometheus-agent-a", "prometheus-agent-b", "node-exporter",
                "cadvisor", "ebpf-exporter", "chrony-exporter"):
        assert SERVICES[nom]["profiles"] == ["observation"], nom


def test_exporteur_ebpf_isole() -> None:
    """D9 : seul ce conteneur est privilégié ; il nomme les nœuds du Compose."""
    service = SERVICES["ebpf-exporter"]
    assert service["privileged"] is True
    noeuds = service["environment"]["EBPF_NOEUDS"].split(",")
    assert set(noeuds) <= set(SERVICES)
    systeme = ("edge-a", "edge-b", "cloud", "cloud-worker", "postgres")
    assert not any(SERVICES[nom].get("privileged") for nom in systeme)


def test_regles_des_horloges_chargees() -> None:
    config = yaml.safe_load((PROM / "observation.yml").read_text())
    assert config["rule_files"] == ["/etc/prometheus/regles.yml"]
    montages = SERVICES["prometheus"]["volumes"]
    assert "./observability/prometheus/regles.yml:/etc/prometheus/regles.yml:ro" in montages
    regles = yaml.safe_load((PROM / "regles.yml").read_text())
    noms = {r["record"] for g in regles["groups"] for r in g["rules"]}
    assert noms == {"vidp:horloge_erreur_max_secondes",
                    "vidp:incertitude_delai_edge_cloud_secondes"}


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool absent")
def test_regles_par_promtool() -> None:
    """Tests unitaires des règles (regles_test.yml), si promtool est installé."""
    sortie = subprocess.run([shutil.which("promtool") or "promtool", "test", "rules",  # noqa: S603
                             "regles_test.yml"], cwd=PROM, capture_output=True, text=True)
    assert sortie.returncode == 0, sortie.stdout + sortie.stderr


def test_exporteur_chrony_reseau_de_l_hote_sans_privilege() -> None:
    service = SERVICES["chrony-exporter"]
    assert service["network_mode"] == "host" and not service.get("privileged")
    assert service["cap_drop"] == ["ALL"] and service["read_only"] is True

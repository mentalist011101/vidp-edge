"""Configuration de l'Edge : variables d'environnement uniquement (préfixe EDGE_)."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class EdgeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EDGE_", env_file=None, extra="ignore")

    node_id: str  # EDGE_NODE_ID, obligatoire : identité du nœud dans chaque événement
    buffer_dir: Path = Path("/data/buffer")  # EDGE_BUFFER_DIR : volume dédié (D4)
    cloud_url: str = "http://cloud:8000"  # EDGE_CLOUD_URL : utilisé à partir de S1-5
    http_host: str = "0.0.0.0"  # noqa: S104  (écoute dans le conteneur)
    http_port: int = 8000
    log_level: str = "INFO"

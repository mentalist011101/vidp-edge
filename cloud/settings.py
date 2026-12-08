"""Configuration du Cloud : variables d'environnement uniquement (préfixe CLOUD_)."""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class CloudSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLOUD_", env_file=None, extra="ignore")

    # CLOUD_DATABASE_URL, ex. postgresql://vidp@postgres:5432/vidp. Absente : jamais prêt.
    database_url: str | None = None
    db_timeout_s: int = 2
    http_host: str = "0.0.0.0"  # noqa: S104  (écoute dans le conteneur)
    http_port: int = 8000
    log_level: str = "INFO"

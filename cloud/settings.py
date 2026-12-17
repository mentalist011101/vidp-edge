"""Configuration du Cloud : variables d'environnement uniquement (préfixe CLOUD_)."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class CloudSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLOUD_", env_file=None, extra="ignore")

    # CLOUD_DATABASE_URL, ex. postgresql://vidp@postgres:5432/vidp. Absente : jamais prêt.
    database_url: str | None = None
    db_timeout_s: int = 2
    db_pool_max: int = 8
    # Applique les migrations manquantes au démarrage (python -m cloud).
    migrate_on_start: bool = True
    # Volume des segments et des listes HLS (F6).
    media_dir: Path = Path("/data/media")
    # Taille maximale d'un segment reçu ; au-delà : 422 trop_gros (segment de 6 s ≈ 1 Mo, S0-4).
    max_segment_octets: int = 20_000_000
    # Origines autorisées à appeler l'API depuis un navigateur (CORS), séparées par des virgules ;
    # en développement, le serveur du front : http://localhost:5173. Vide en déploiement : le
    # front est servi par Nginx sur la même origine que l'API (INTERFACES.md, section 8).
    cors_origins: str = ""
    http_host: str = "0.0.0.0"  # noqa: S104  (écoute dans le conteneur)
    http_port: int = 8000
    log_level: str = "INFO"

    def origines_cors(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

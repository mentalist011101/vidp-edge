"""Configuration du Cloud : variables d'environnement uniquement (préfixe CLOUD_)."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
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
    # Bascule 360p/480p (S0-3, S3-3) : un 480p en retard est remplacé par le 360p dans la liste
    # 480p quand le 360p a au moins ce nombre de segments d'avance ; 0 : jamais. 2 : l'Edge
    # envoie le 360p d'un segment avant son 480p, un segment de retard est donc normal.
    # Valeur de départ, non mesurée : à vérifier sous bridage (S5).
    hls_avance_substitution: int = Field(default=2, ge=0)
    # Taille maximale d'un segment reçu ; au-delà : 422 trop_gros (segment de 6 s ≈ 1 Mo, S0-4).
    max_segment_octets: int = 20_000_000
    # Origines autorisées à appeler l'API depuis un navigateur (CORS), séparées par des virgules ;
    # en développement, le serveur du front : http://localhost:5173. Vide en déploiement : le
    # front est servi par Nginx sur la même origine que l'API (INTERFACES.md, section 8).
    cors_origins: str = ""
    # Worker (python -m cloud.worker, D11) : types de travaux traités, séparés par des virgules ;
    # vide : worker inactif.
    worker_types: str = ""
    # Nom dans la file et les journaux ; vide : nom de la machine (du pod en Kubernetes).
    worker_name: str = ""
    # Durée limite d'un travail pris : au-delà, il est remis en file (worker tué ou bloqué).
    # Doit dépasser le plus long traitement attendu (retranscription d'un bloc : ≈ 52 s mesurées
    # sur 2 vCPU, S0-1 ter).
    worker_duree_limite_s: float = 300.0
    # Attente quand la file est vide, avant de regarder à nouveau.
    worker_attente_s: float = 2.0
    # Attente avant de reprendre un travail échoué : base doublée à chaque prise, plafonnée.
    worker_reprise_base_s: float = 30.0
    worker_reprise_plafond_s: float = 600.0
    # Volume de travail des workers (blocs audio reçus…), hors de /media : jamais servi.
    travail_dir: Path = Path("/data/travail")
    # Retranscription (D7 révisé) : modèle du Cloud, retenu par S0-1 ter ; son déploiement en
    # pire cas (4 Go) est tranché par le débat #58. Dossier des modèles inclus dans l'image
    # (<dossier>/<modèle>/model.bin) ; fils de calcul (0 : choix de CTranslate2) ; faisceau.
    whisper_modele: str = "large-v3-turbo"
    whisper_dossier: Path | None = Path("/opt/whisper")
    whisper_threads: int = 0
    whisper_faisceau: int = 5
    http_host: str = "0.0.0.0"  # noqa: S104  (écoute dans le conteneur)
    http_port: int = 8000
    log_level: str = "INFO"

    def origines_cors(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

"""Configuration de l'Edge : variables d'environnement uniquement (préfixe EDGE_)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class EdgeSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="EDGE_", env_file=None, extra="ignore")

    node_id: str  # EDGE_NODE_ID, obligatoire : identité du nœud dans chaque événement
    buffer_dir: Path = Path("/data/buffer")  # EDGE_BUFFER_DIR : volume dédié (D4)
    cloud_url: str = "http://cloud:8000"  # EDGE_CLOUD_URL : adresse du Cloud pour l'envoyeur
    # mTLS (S5-1, D9) avec une adresse https:// : CA du Cloud, certificat et clé de cet Edge,
    # fichiers montés au démarrage (secrets hors de l'image). Vides : HTTP simple (développement).
    tls_ca: Path | None = None  # EDGE_TLS_CA
    tls_cert: Path | None = None  # EDGE_TLS_CERT
    tls_cle: Path | None = None  # EDGE_TLS_CLE
    envoyeur: bool = True  # EDGE_ENVOYEUR=false : envoyeur non démarré (S1-5)
    envois_simultanes: int = 2  # EDGE_ENVOIS_SIMULTANES : D4, « 2 ou 3, à mesurer » (S2-2)
    part_rattrapage: float = 0.3  # EDGE_PART_RATTRAPAGE : part des octets au rattrapage (S2-2)
    # Paliers et originaux (S2-3, D4), valeurs de départ à mesurer : jauge des paliers (octets en
    # attente d'envoi) et espace des morceaux de l'original.
    plafond_envoi_mo: int = 256  # EDGE_PLAFOND_ENVOI_MO
    plafond_originaux_mo: int = 4096  # EDGE_PLAFOND_ORIGINAUX_MO
    # Politique adaptative (S3-2, D5), seuils de départ à fixer par la mesure : retard de
    # traitement (Edge débordé / de nouveau à l'aise), autonomie du buffer (lien mauvais / de
    # nouveau bon), durée minimale d'une décision.
    politique_retard_haut_s: float = 90.0  # EDGE_POLITIQUE_RETARD_HAUT_S
    politique_retard_bas_s: float = 45.0  # EDGE_POLITIQUE_RETARD_BAS_S
    politique_autonomie_basse_s: float = 300.0  # EDGE_POLITIQUE_AUTONOMIE_BASSE_S
    politique_autonomie_haute_s: float = 600.0  # EDGE_POLITIQUE_AUTONOMIE_HAUTE_S
    politique_duree_min_s: float = 60.0  # EDGE_POLITIQUE_DUREE_MIN_S
    # EDGE_SOURCE_URL : flux de la caméra (rtsp://camera:8554/cam1), un fichier vidéo, ou
    # « mire » (image et son de test générés par ffmpeg). Vide : le découpeur ne démarre pas.
    source_url: str | None = None
    # EDGE_SOURCE_FINIE : la source s'arrête pour de bon (PUT …/fin envoyé quand ffmpeg finit sans
    # erreur). Vide : déduit de la source (fichier ou « mire:<durée> » oui ; RTSP et « mire »
    # non). true pour une caméra sans boucle (CAMERA_BOUCLE=0).
    source_finie: bool | None = None
    # EDGE_TRAITEMENT (contrat, section 7) : « edge » (Edge-first) ou « cloud » (baseline
    # Cloud-only : l'Edge ne garde que l'original et l'envoie ; le Cloud transcode et transcrit).
    traitement: Literal["edge", "cloud"] = "edge"
    flux: str = "cam1"  # EDGE_FLUX : nom du flux, début de l'identifiant des vidéos
    titre: str = "Caméra 1"  # EDGE_TITRE : titre affiché des vidéos du flux
    # EDGE_IMPORTS_DIR : dossier des fichiers importés (entree/, acceptes/, quarantaine/), sur
    # son propre volume, hors du buffer plafonné (D4). Vide : l'ingestion ne démarre pas.
    imports_dir: Path | None = None
    # EDGE_IMPORT_TEMPS_REEL : fichiers importés découpés à vitesse réelle (charge d'une caméra de
    # plus) ; false : aussi vite que le CPU le permet, au détriment du direct.
    import_temps_reel: bool = True
    # Audio des blocs en Opus pour la retranscription au Cloud (#116, contrat de #20). Activé par
    # défaut depuis #136 (le Cloud a PUT /api/v1/audio, #124) ; il est aussi la condition du
    # déport (S3-2, #132). EDGE_AUDIO_OPUS=false le désactive (rien n'est retranscrit au Cloud).
    audio_opus: bool = True
    # Transcripteur (S1-3). EDGE_TRANSCRIPTEUR=false le désactive (Edge sans Whisper).
    transcripteur: bool = True
    whisper_modele: str = "small"  # EDGE_WHISPER_MODELE : modèle faster-whisper (D7)
    # EDGE_WHISPER_DOSSIER : dossier des modèles (<dossier>/<modèle>/model.bin) ; /opt/whisper
    # dans l'image, où small est inclus. Hors de l'image, faster-whisper le télécharge ici.
    whisper_dossier: Path | None = None
    whisper_threads: int = 0  # EDGE_WHISPER_THREADS : fils de calcul, 0 = choix de CTranslate2
    # Budget de D7 : au-delà, le brouillon est abandonné si le lien vers le Cloud est disponible
    # (une confirmation depuis moins de EDGE_FENETRE_LIEN_S), terminé sinon.
    budget_bloc_s: float = 15.0  # EDGE_BUDGET_BLOC_S
    fenetre_lien_s: float = 60.0  # EDGE_FENETRE_LIEN_S
    # EDGE_RETARD_MAX_S : garde-fou de D7, bloc en attente depuis plus longtemps non transcrit.
    # Vide (défaut) : désactivé, le seuil relève de D5 et sera fixé par la mesure.
    retard_max_s: float | None = None
    http_host: str = "0.0.0.0"  # noqa: S104  (écoute dans le conteneur)
    http_port: int = 8000
    log_level: str = "INFO"

"""Blocs de l'Edge lancés dans le même conteneur (décision du 2026-12-11).

Le découpeur, puis le transcripteur (S1-3) et l'envoyeur (S1-5), tournent chacun dans son fil
d'exécution et ne communiquent que par le volume de l'Edge (docs/INTERFACES.md, section 5).
Les séparer plus tard en conteneurs ne demanderait qu'un point d'entrée par bloc.
"""

from __future__ import annotations

import logging
import threading

from edge.audio import ConfigAudio, EncodeurAudio
from edge.decoupeur import ConfigDecoupeur, Decoupeur
from edge.envoyeur import ConfigEnvoyeur, Envoyeur
from edge.importeur import ConfigImporteur, Importeur
from edge.ingestion import ConfigIngestion, Ingestion
from edge.paliers import MO, ConfigPaliers
from edge.politique import ConfigPolitique
from edge.settings import EdgeSettings
from edge.transcripteur import ConfigTranscripteur, MoteurIsole, Transcripteur

log = logging.getLogger("edge.blocs")


def _proteger(nom: str, cible, arret: threading.Event) -> None:
    """Exécute un bloc ; une erreur inattendue est journalisée, puis le bloc repart."""
    while not arret.is_set():
        try:
            cible(arret)
        except Exception:  # un bloc qui plante ne doit pas arrêter les autres
            log.exception("erreur inattendue, redémarrage du bloc", extra={"bloc": nom})
            arret.wait(5)


def demarrer(settings: EdgeSettings, arret: threading.Event) -> list[threading.Thread]:
    """Démarre les blocs configurés ; ils s'arrêtent quand `arret` est levé."""
    blocs = {}
    if settings.source_url:
        decoupeur = Decoupeur(ConfigDecoupeur(
            node=settings.node_id, flux=settings.flux, titre=settings.titre,
            source=settings.source_url, racine=settings.buffer_dir,
            traitement=settings.traitement, source_finie=settings.source_finie,
        ))
        blocs["decoupeur"] = decoupeur.executer
    else:
        log.info("EDGE_SOURCE_URL absent : découpeur non démarré")
    if settings.imports_dir:
        blocs["ingestion"] = Ingestion(ConfigIngestion(racine=settings.imports_dir)).executer
        blocs["importeur"] = Importeur(ConfigImporteur(
            imports=settings.imports_dir, buffer=settings.buffer_dir, node=settings.node_id,
            temps_reel=settings.import_temps_reel,
        )).executer
    else:
        log.info("EDGE_IMPORTS_DIR absent : ingestion des imports non démarrée")
    if settings.transcripteur:
        moteur = MoteurIsole.whisper(settings.whisper_modele, settings.whisper_dossier,
                                     settings.whisper_threads)
        transcripteur = Transcripteur(ConfigTranscripteur(
            racine=settings.buffer_dir, budget_s=settings.budget_bloc_s,
            fenetre_lien_s=settings.fenetre_lien_s, retard_max_s=settings.retard_max_s,
        ), moteur)
        blocs["transcripteur"] = transcripteur.executer
    else:
        log.info("EDGE_TRANSCRIPTEUR=false : transcripteur non démarré")
    if settings.audio_opus:
        blocs["audio"] = EncodeurAudio(ConfigAudio(racine=settings.buffer_dir)).executer
    else:
        log.info("EDGE_AUDIO_OPUS=false : audio des blocs non encodé pour le Cloud")
    if settings.envoyeur:
        # La construction vérifie le buffer (S2-1) : elle doit finir avant le démarrage des
        # fils, pour qu'aucun producteur n'écrive pendant la vérification.
        paliers = ConfigPaliers(plafond_envoi=settings.plafond_envoi_mo * MO,
                                plafond_originaux=settings.plafond_originaux_mo * MO)
        envoyeur = Envoyeur(ConfigEnvoyeur(racine=settings.buffer_dir,
                                           cloud_url=settings.cloud_url,
                                           tls_ca=settings.tls_ca,
                                           tls_cert=settings.tls_cert,
                                           tls_cle=settings.tls_cle,
                                           envois_simultanes=settings.envois_simultanes,
                                           part_rattrapage=settings.part_rattrapage,
                                           paliers=paliers,
                                           politique=ConfigPolitique(
                                               retard_haut_s=settings.politique_retard_haut_s,
                                               retard_bas_s=settings.politique_retard_bas_s,
                                               autonomie_basse_s=settings
                                               .politique_autonomie_basse_s,
                                               autonomie_haute_s=settings
                                               .politique_autonomie_haute_s,
                                               duree_min_s=settings.politique_duree_min_s,
                                               deport_possible=settings.audio_opus)))
        blocs["envoyeur"] = envoyeur.executer
    else:
        log.info("EDGE_ENVOYEUR=false : envoyeur non démarré")
    fils = []
    for nom, cible in blocs.items():
        fil = threading.Thread(target=_proteger, args=(nom, cible, arret), name=nom, daemon=True)
        fil.start()
        fils.append(fil)
        log.info("bloc démarré", extra={"bloc": nom})
    return fils

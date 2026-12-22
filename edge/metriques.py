"""Métriques applicatives de l'Edge (S4-1, D8), exposées sur /metrics au format Prometheus.

Partie A (#129) : découpeur, transcripteur, ingestion et importeur. Les métriques de l'envoyeur
et du buffer (palier, jauge, pertes, latences d'envoi) relèvent de leur lot.

Les blocs tournent dans le même processus que l'API (edge/blocs.py) : un seul registre, celui
de prometheus_client par défaut. Les durées sont en secondes ; un histogramme donne le nombre
d'observations, leur somme et leur répartition par seuil (le p95 se calcule dans Prometheus).
Aucun libellé par vidéo ni par segment : le nombre de séries resterait sans borne. L'identifiant
de chaque événement est dans les journaux (D8), pas dans les métriques.
"""

from __future__ import annotations

from datetime import datetime

from prometheus_client import Counter, Histogram

# Seuils des histogrammes : autour des grandeurs du contrat (segment de 6 s, bloc de 30 s,
# budget de 15 s de D7), sans prétention de mesure.
_RETARD_S = (1, 2, 4, 6, 8, 10, 15, 20, 30, 60, 120)
_CALCUL_S = (1, 2, 5, 10, 15, 20, 30, 45, 60, 120)
_ATTENTE_S = (5, 10, 20, 30, 45, 60, 90, 120, 300, 600)

elements_publies = Counter(
    "vidp_edge_elements_publies", "Éléments publiés par le découpeur (descripteur déposé)",
    ["type", "variante", "mode"])
retard_publication = Histogram(
    "vidp_edge_retard_publication_secondes",
    "Direct : publication d'un segment − fin de ses images dans la vidéo (découpe et attente)",
    ["variante"], buckets=_RETARD_S)
reprises_ffmpeg = Counter(
    "vidp_edge_reprises_ffmpeg", "Lancements de ffmpeg par le découpeur", ["mode"])
blocs_transcrits = Counter(
    "vidp_edge_blocs_transcrits",
    "Blocs audio traités : texte, sans_voix ou abandonne (brouillon abandonné, D7)", ["resultat"])
brouillons_abandonnes = Counter(
    "vidp_edge_brouillons_abandonnes", "Brouillons abandonnés par cause (budget, retard)",
    ["cause"])
calcul_bloc = Histogram(
    "vidp_edge_calcul_bloc_secondes", "Temps de calcul d'un bloc (VAD et Whisper, calcul_s)",
    buckets=_CALCUL_S)
retard_transcription = Histogram(
    "vidp_edge_retard_transcription_secondes",
    "Sous-titres prêts − bloc audio prêt (attente dans la file et calcul)", buckets=_ATTENTE_S)
imports = Counter(
    "vidp_edge_imports", "Fichiers importés : accepte, ou raison de la quarantaine", ["resultat"])
imports_decoupes = Counter("vidp_edge_imports_decoupes", "Fichiers importés découpés en entier")
imports_pauses = Counter(
    "vidp_edge_imports_pauses", "Pauses des imports, buffer trop plein (D4 : lecture ralentie)")


def instant(horodatage: str) -> float:
    """Horodatage du contrat (UTC, « Z ») en secondes depuis l'époque."""
    return datetime.fromisoformat(horodatage.replace("Z", "+00:00")).timestamp()

"""Métriques applicatives de l'Edge (S4-1, D8), exposées sur /metrics au format Prometheus.

Partie A (#129) : découpeur, transcripteur, ingestion et importeur.
Partie B (#143) : envoyeur, buffer, paliers, politique et audio Opus (section en fin de fichier).

Les blocs tournent dans le même processus que l'API (edge/blocs.py) : un seul registre, celui
de prometheus_client par défaut. Les durées sont en secondes ; un histogramme donne le nombre
d'observations, leur somme et leur répartition par seuil (le p95 se calcule dans Prometheus).
Aucun libellé par vidéo ni par segment : le nombre de séries resterait sans borne. L'identifiant
de chaque événement est dans les journaux (D8), pas dans les métriques.
"""

from __future__ import annotations

from datetime import datetime

from prometheus_client import Counter, Gauge, Histogram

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


# --- Partie B (#143) : envoyeur, buffer, paliers, politique, audio ----------------------------
# Étape « attente et envoi » d'un élément sur l'Edge : de sa production (`produit` du
# descripteur) à la confirmation du Cloud. Coupure comprise : les seuils vont jusqu'à 1 h.
_SEJOUR_S = (1, 2, 5, 10, 20, 30, 60, 120, 300, 600, 1800, 3600)
_REQUETE_S = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10)

envois = Counter(
    "vidp_edge_envois",
    "Réponses aux envois par variante : confirme (201), deja_recu (200), refuse (409, 422), "
    "erreur_cloud (autre code, nouvel essai), reseau (Cloud injoignable)", ["variante", "issue"])
octets_confirmes = Counter(
    "vidp_edge_octets_confirmes", "Octets confirmés par le Cloud, par variante et par part du "
    "débit (direct, rattrapage ; hors_partage pour la vidéo et les sous-titres)",
    ["variante", "flux"])
sejour_edge = Histogram(
    "vidp_edge_sejour_secondes",
    "Confirmation du Cloud − production sur l'Edge (attente dans le buffer et envoi)",
    ["variante"], buckets=_SEJOUR_S)
duree_requete = Histogram(
    "vidp_edge_duree_requete_secondes", "Durée d'un PUT vers le Cloud qui a reçu une réponse",
    buckets=_REQUETE_S)
attente_elements = Gauge(
    "vidp_edge_attente_elements", "Éléments en attente d'envoi (backlog du protocole)")
attente_octets = Gauge(
    "vidp_edge_attente_octets", "Octets en attente d'envoi (jauge des paliers, S2-3)")
palier = Gauge("vidp_edge_palier", "Palier de dégradation actif (0, 1 ou 2 ; S2-3)")
lien_coupe = Gauge("vidp_edge_lien_coupe", "1 si l'envoyeur voit le Cloud injoignable")
originaux_octets = Gauge(
    "vidp_edge_originaux_octets", "Espace occupé par les morceaux de l'original (S2-3)")
pertes = Gauge(
    "vidp_edge_pertes", "Pertes cumulées par raison, lues dans les compteurs du buffer (S2-1) : "
    "elles survivent à un redémarrage", ["raison"])
decision = Gauge(
    "vidp_edge_decision", "Décision de la politique par flux (S3-2) : 1 pour la décision en "
    "cours, 0 pour les autres", ["flux", "decision"])
changements_decision = Counter(
    "vidp_edge_changements_decision", "Changements de décision de la politique, par flux et par "
    "nouvelle décision", ["flux", "decision"])
blocs_opus = Counter(
    "vidp_edge_blocs_opus", "Blocs audio encodés en Opus (encode) ou en échec (echec)",
    ["resultat"])


def instant(horodatage: str) -> float:
    """Horodatage du contrat (UTC, « Z ») en secondes depuis l'époque."""
    return datetime.fromisoformat(horodatage.replace("Z", "+00:00")).timestamp()

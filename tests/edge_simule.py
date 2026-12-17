"""Edge simulé pour les tests de panne (S2-4) : un producteur et l'envoyeur, dans un processus.

    python -m tests.edge_simule RACINE URL --segments 40 --periode-s 1

Le producteur dépose la vidéo, puis à chaque période un segment 360p et 480p (et un bloc de
sous-titres tous les 5 segments), horodatés à l'heure réelle (le partage direct / rattrapage
s'applique donc comme en vrai), comme B2 et B3, par `tests.outils_envoi.deposer` (fichier
`.tmp` puis renommage, puis descripteur `.tmp` puis renommage). Au redémarrage, il reprend sans
rien refaire : un élément dont le descripteur est publié (dans a-envoyer/ ou envoye/) est sauté.

L'envoyeur est construit avant le démarrage du producteur, comme dans edge/blocs.py : la
vérification du buffer se termine avant toute nouvelle écriture. SIGTERM arrête proprement ;
les tests utilisent aussi SIGKILL (kill -9) pour simuler un arrêt brutal.
"""

from __future__ import annotations

import argparse
import signal
import threading
from pathlib import Path

from common.ids import EventId
from common.timeutil import utc_now
from edge.buffer import A_ENVOYER, ENVOYE
from edge.envoyeur import ConfigEnvoyeur, Envoyeur
from tests.outils_envoi import NODE, VIDEO, deposer

PERIODE_ST = 5  # un bloc de sous-titres tous les 5 segments


def attendus(segments: int) -> list[str]:
    """Clés de tout ce que produit un Edge simulé de `segments` segments."""
    cles = [EventId(NODE, VIDEO, None, None).key()]
    for n in range(segments):
        if n % PERIODE_ST == 0:
            cles.append(EventId(NODE, VIDEO, n // PERIODE_ST, "st").key())
        cles += [EventId(NODE, VIDEO, n, v).key() for v in ("360p", "480p")]
    return cles


def _publie(racine: Path, cle: str) -> bool:
    nom = cle.replace("/", "__") + ".json"
    return (racine / A_ENVOYER / nom).exists() or (racine / ENVOYE / nom).exists()


def produire(racine: Path, segments: int, periode_s: float, arret: threading.Event) -> None:
    if not _publie(racine, EventId(NODE, VIDEO, None, None).key()):
        deposer(racine, "video")
    for n in range(segments):
        nouveau = False
        if n % PERIODE_ST == 0 and not _publie(racine, EventId(NODE, VIDEO, n // PERIODE_ST,
                                                                "st").key()):
            deposer(racine, "st", n // PERIODE_ST, "st")
            nouveau = True
        for variante in ("360p", "480p"):
            if not _publie(racine, EventId(NODE, VIDEO, n, variante).key()):
                deposer(racine, "segment", n, variante, produit=utc_now())
                nouveau = True
        if nouveau and arret.wait(periode_s):
            return


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    arguments.add_argument("racine", type=Path)
    arguments.add_argument("url")
    arguments.add_argument("--segments", type=int, default=20)
    arguments.add_argument("--periode-s", type=float, default=1.0)
    arguments.add_argument("--delai-requete-s", type=float, default=10.0)
    a = arguments.parse_args()

    arret = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: arret.set())
    envoyeur = Envoyeur(ConfigEnvoyeur(racine=a.racine, cloud_url=a.url,
                                       delai_requete_s=a.delai_requete_s, scrutation_s=0.1))
    producteur = threading.Thread(target=produire, daemon=True,
                                  args=(a.racine, a.segments, a.periode_s, arret))
    producteur.start()
    envoyeur.executer(arret)


if __name__ == "__main__":
    main()

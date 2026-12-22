"""Couche d'accès au stockage des vidéos du Cloud (F6, D11).

Arborescence (docs/INTERFACES.md, section 9) :

    <racine>/<node>/<video>/maitre.m3u8
    <racine>/<node>/<video>/<variante>/index.m3u8
    <racine>/<node>/<video>/<variante>/seg_000017.ts

Tout passe par cette classe : le jour où les segments vont dans un stockage objet (S3),
seule elle change (D11). Chaque écriture est atomique (fichier .tmp puis renommage) : Nginx
ou FastAPI ne servent jamais un segment ou une liste à moitié écrits.
"""

from __future__ import annotations

import re
from pathlib import Path

from cloud.hls import nom_segment
from common.contrat import IDENT
from common.fichiers import ecrire_atomique

VARIANTES_VIDEO = ("360p", "480p")
_IDENT = re.compile(IDENT)


class Stockage:
    def __init__(self, racine: Path) -> None:
        self.racine = racine

    def dossier_video(self, node: str, video: str) -> Path:
        # Les identifiants entrent dans un chemin : on refuse tout ce qui pourrait en sortir.
        for nom, valeur in (("node", node), ("video", video)):
            if not _IDENT.fullmatch(valeur):
                raise ValueError(f"{nom} invalide : {valeur!r}")
        return self.racine / node / video

    def _dossier_variante(self, node: str, video: str, variante: str) -> Path:
        if variante not in VARIANTES_VIDEO:
            raise ValueError(f"variante invalide : {variante!r}")
        return self.dossier_video(node, video) / variante

    def chemin_segment(self, node: str, video: str, variante: str, numero: int) -> Path:
        if numero < 0:
            raise ValueError(f"numéro invalide : {numero}")
        return self._dossier_variante(node, video, variante) / nom_segment(numero)

    def ecrire_segment(
        self, node: str, video: str, variante: str, numero: int, contenu: bytes
    ) -> Path:
        chemin = self.chemin_segment(node, video, variante, numero)
        ecrire_atomique(chemin, contenu)
        return chemin

    def ecrire_liste_variante(self, node: str, video: str, variante: str, texte: str,
                              nom: str = "index.m3u8") -> None:
        """`index.m3u8` (liste qui grandit) ou `complet.m3u8` (480p complet, S3-3)."""
        dossier = self._dossier_variante(node, video, variante)
        ecrire_atomique(dossier / nom, texte.encode())

    def ecrire_liste_maitresse(self, node: str, video: str, texte: str) -> None:
        ecrire_atomique(self.dossier_video(node, video) / "maitre.m3u8", texte.encode())

    @staticmethod
    def url_maitresse(node: str, video: str) -> str:
        """Chemin public de la liste maîtresse (champ `hls` de l'API de lecture, F5)."""
        return f"/media/{node}/{video}/maitre.m3u8"


# Noms des fichiers reçus pour traitement : les mêmes que dans le buffer de l'Edge (F2).
NOMS_RECUS = {"opus": "blk_{:06d}.opus", "original": "orig_{:06d}.ts"}


class DepotTravail:
    """Volume de travail du Cloud : éléments reçus pour être traités, jamais servis.

    <racine>/<node>/<video>/opus/blk_000003.opus
    <racine>/<node>/<video>/original/orig_000017.ts
    <racine>/<node>/<video>/blocs/blk_000003.wav      # extrait des morceaux (Cloud-only)
    """

    def __init__(self, racine: Path) -> None:
        self.racine = racine
        self._videos = Stockage(racine)  # même contrôle des identifiants

    def relatif(self, node: str, video: str, variante: str, numero: int) -> Path:
        """Chemin relatif à la racine : c'est lui qu'on donne aux travaux."""
        if variante not in NOMS_RECUS:
            raise ValueError(f"variante invalide : {variante!r}")
        if numero < 0:
            raise ValueError(f"numéro invalide : {numero}")
        dossier = self._videos.dossier_video(node, video).relative_to(self.racine)
        return dossier / variante / NOMS_RECUS[variante].format(numero)

    def relatif_bloc(self, node: str, video: str, bloc: int) -> Path:
        """Bloc audio WAV extrait des morceaux de l'original (mode Cloud-only)."""
        if bloc < 0:
            raise ValueError(f"bloc invalide : {bloc}")
        dossier = self._videos.dossier_video(node, video).relative_to(self.racine)
        return dossier / "blocs" / f"blk_{bloc:06d}.wav"

    def ecrire(self, node: str, video: str, variante: str, numero: int, contenu: bytes) -> Path:
        """Écrit l'élément (.tmp puis renommage, D4) ; renvoie son chemin relatif."""
        relatif = self.relatif(node, video, variante, numero)
        ecrire_atomique(self.racine / relatif, contenu)
        return relatif


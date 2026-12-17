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

    def ecrire_liste_variante(self, node: str, video: str, variante: str, texte: str) -> None:
        dossier = self._dossier_variante(node, video, variante)
        ecrire_atomique(dossier / "index.m3u8", texte.encode())

    def ecrire_liste_maitresse(self, node: str, video: str, texte: str) -> None:
        ecrire_atomique(self.dossier_video(node, video) / "maitre.m3u8", texte.encode())

    @staticmethod
    def url_maitresse(node: str, video: str) -> str:
        """Chemin public de la liste maîtresse (champ `hls` de l'API de lecture, F5)."""
        return f"/media/{node}/{video}/maitre.m3u8"

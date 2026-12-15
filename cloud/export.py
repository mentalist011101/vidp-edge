"""Export des sous-titres en SRT et WebVTT (S2-5, D11) : fonctions pures.

SRT : format le plus répandu (VLC, lecteurs de bureau). WebVTT : format des navigateurs
(élément <track>). Les deux listent des « répliques » : un numéro (SRT), un intervalle de
temps, un texte, puis une ligne vide.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

# Durée minimale d'une réplique dont la fin n'est pas après le début (cas dégénéré de Whisper).
DUREE_MIN_S = 0.5


@dataclass(frozen=True)
class Replique:
    debut_s: float  # depuis le début de la vidéo (INTERFACES.md, section 3)
    fin_s: float
    texte: str


def _temps(secondes: float, separateur: str) -> str:
    """HH:MM:SS,mmm (SRT) ou HH:MM:SS.mmm (WebVTT), arrondi à la milliseconde."""
    ms = round(max(secondes, 0.0) * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{separateur}{ms:03d}"


def _nettoyer(texte: str) -> str:
    """Une seule ligne, sans « --> » : une ligne vide ou une flèche casseraient la réplique."""
    return " ".join(texte.replace("-->", "->").split())


def _preparer(repliques: Iterable[Replique]) -> list[Replique]:
    """Répliques non vides, dans l'ordre du temps, avec une fin après le début."""
    propres = []
    for r in sorted(repliques, key=lambda r: (r.debut_s, r.fin_s)):
        texte = _nettoyer(r.texte)
        if texte:
            fin = r.fin_s if r.fin_s > r.debut_s else r.debut_s + DUREE_MIN_S
            propres.append(Replique(r.debut_s, fin, texte))
    return propres


def srt(repliques: Iterable[Replique]) -> str:
    blocs = [
        f"{i}\n{_temps(r.debut_s, ',')} --> {_temps(r.fin_s, ',')}\n{r.texte}\n"
        for i, r in enumerate(_preparer(repliques), start=1)
    ]
    return "\n".join(blocs)


def _echapper_vtt(texte: str) -> str:
    """WebVTT interprète < et & (balises, entités) : on les échappe pour afficher du texte."""
    return texte.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def webvtt(repliques: Iterable[Replique]) -> str:
    blocs = [
        f"{_temps(r.debut_s, '.')} --> {_temps(r.fin_s, '.')}\n{_echapper_vtt(r.texte)}\n"
        for r in _preparer(repliques)
    ]
    return "\n".join(["WEBVTT\n", *blocs])

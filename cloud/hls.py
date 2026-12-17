"""Listes HLS du Cloud (F6, D11) : fonctions pures, sans base ni disque.

Une liste par variante (360p, 480p) et une liste maîtresse qui les référence. Le Cloud les
réécrit à chaque segment reçu, pour qu'une vidéo se lise pendant son traitement (D1).

Règles du contrat (docs/INTERFACES.md, section 9) :
- `#EXT-X-PLAYLIST-TYPE:EVENT` : la liste ne fait que grandir, le lecteur la recharge ;
- seulement la suite continue de segments depuis le numéro 0 : un trou arrête la liste ;
- `#EXT-X-DISCONTINUITY` quand la reprise change entre deux segments consécutifs (ffmpeg a
  redémarré : horodatages et paramètres d'encodage repartent de zéro) ;
- `#EXT-X-ENDLIST` une fois la fin reçue et la suite continue complète ;
- `#EXTINF` = durée envoyée par l'Edge, pas la durée nominale.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

# Version 3 du protocole : nécessaire pour des durées #EXTINF décimales (RFC 8216, 7).
VERSION_HLS = 3


@dataclass(frozen=True)
class SegmentHls:
    """Ce qu'il faut savoir d'un segment reçu pour l'écrire dans une liste."""

    numero: int
    reprise: int
    duree_s: float
    octets: int = 0


@dataclass(frozen=True)
class VarianteHls:
    """Une entrée de la liste maîtresse."""

    nom: str  # 360p ou 480p
    debit_bits_s: int  # attribut BANDWIDTH : débit de crête (RFC 8216, 4.3.4.2)


def nom_segment(numero: int) -> str:
    """Nom du fichier d'un segment, le même que sur l'Edge : seg_000017.ts."""
    return f"seg_{numero:06d}.ts"


def suite_continue(segments: Iterable[SegmentHls]) -> list[SegmentHls]:
    """Segments 0, 1, 2… dans l'ordre, jusqu'au premier numéro manquant (exclu)."""
    par_numero = {s.numero: s for s in segments}
    suite: list[SegmentHls] = []
    while len(suite) in par_numero:
        suite.append(par_numero[len(suite)])
    return suite


def liste_complete(suite: list[SegmentHls], dernier_segment: int | None) -> bool:
    """Vrai si la fin est connue et que la suite continue va jusqu'au dernier segment."""
    if dernier_segment is None:
        return False
    return len(suite) == dernier_segment + 1


def duree_cible(suite: list[SegmentHls], nominale_s: int) -> int:
    """`#EXT-X-TARGETDURATION` : au moins la durée nominale, et jamais sous une durée reçue.

    RFC 8216 (4.3.3.1) : chaque durée arrondie doit être ≤ cette valeur ; l'arrondi par
    excès la respecte dans tous les cas.
    """
    plus_longue = max((math.ceil(s.duree_s) for s in suite), default=0)
    return max(nominale_s, plus_longue)


def liste_variante(
    segments: Iterable[SegmentHls], *, nominale_s: int, dernier_segment: int | None = None
) -> str:
    """Texte de `<variante>/index.m3u8`.

    `dernier_segment` vient de l'appel `fin` de l'Edge ; `None` tant que la vidéo continue.
    """
    suite = suite_continue(segments)
    lignes = [
        "#EXTM3U",
        f"#EXT-X-VERSION:{VERSION_HLS}",
        f"#EXT-X-TARGETDURATION:{duree_cible(suite, nominale_s)}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:EVENT",
    ]
    reprise_precedente: int | None = None
    for segment in suite:
        if reprise_precedente is not None and segment.reprise != reprise_precedente:
            lignes.append("#EXT-X-DISCONTINUITY")
        lignes.append(f"#EXTINF:{segment.duree_s:.3f},")
        lignes.append(nom_segment(segment.numero))
        reprise_precedente = segment.reprise
    if liste_complete(suite, dernier_segment):
        lignes.append("#EXT-X-ENDLIST")
    return "\n".join(lignes) + "\n"


def debit_crete(segments: Iterable[SegmentHls]) -> int | None:
    """Débit du segment le plus lourd (bit/s), ou None si aucun segment n'a de taille."""
    debits = [s.octets * 8 / s.duree_s for s in segments if s.octets > 0 and s.duree_s > 0]
    return math.ceil(max(debits)) if debits else None


def liste_maitresse(variantes: Iterable[VarianteHls]) -> str:
    """Texte de `maitre.m3u8`, variantes rangées du plus léger au plus lourd.

    Sans attribut RESOLUTION : la largeur dépend du format de la source (C6 est verticale)
    et le Cloud ne la connaît pas ; hls.js choisit la qualité d'après BANDWIDTH.
    """
    lignes = ["#EXTM3U", f"#EXT-X-VERSION:{VERSION_HLS}"]
    for variante in sorted(variantes, key=lambda v: v.debit_bits_s):
        lignes.append(f"#EXT-X-STREAM-INF:BANDWIDTH={variante.debit_bits_s}")
        lignes.append(f"{variante.nom}/index.m3u8")
    return "\n".join(lignes) + "\n"

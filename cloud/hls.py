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

Bascule 360p/480p (S0-3, option A ; S3-3) : quand le 480p d'un segment est en retard, la liste
480p porte le segment 360p à sa place (`../360p/seg_…ts`), encadré de `#EXT-X-DISCONTINUITY`.
Un lecteur HLS change de qualité selon le débit, pas selon les segments présents : sans cela,
la liste 480p s'arrêterait au premier 480p manquant.
- On ne substitue que si le 360p a au moins `avance` segments d'avance : l'Edge envoie le 360p
  d'un segment avant son 480p (contrat F4), un retard d'un segment est donc normal.
- Une entrée publiée ne change plus (RFC 8216, 6.2.1 : une liste EVENT ne fait que grandir) :
  un segment substitué reste en 360p dans `index.m3u8`, même si son 480p arrive ensuite.
- Quand tout le 480p est arrivé, `complet.m3u8` (VOD, 480p seulement) le propose aux nouveaux
  spectateurs ; la liste maîtresse pointe alors vers elle. Ceux qui lisent déjà gardent
  `index.m3u8`, qui ne change pas.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable
from dataclasses import dataclass

# Version 3 du protocole : nécessaire pour des durées #EXTINF décimales (RFC 8216, 7).
VERSION_HLS = 3

# Variante de repli et variante qui peut l'emprunter (S0-3).
REPLI = "360p"
PRINCIPALE = "480p"
LISTE = "index.m3u8"
LISTE_COMPLETE = "complet.m3u8"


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
    liste: str = LISTE  # index.m3u8, ou complet.m3u8 une fois tout le 480p arrivé


@dataclass(frozen=True)
class Entree:
    """Une ligne de segment dans une liste : le segment, et s'il vient de la variante de repli."""

    segment: SegmentHls
    repli: bool = False

    def uri(self) -> str:
        nom = nom_segment(self.segment.numero)
        return f"../{REPLI}/{nom}" if self.repli else nom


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


def entrees_avec_repli(
    principaux: Iterable[SegmentHls],
    repli: Iterable[SegmentHls],
    *,
    deja_substitues: Collection[int],
    avance: int,
) -> tuple[list[Entree], list[int]]:
    """Entrées de la liste 480p, et numéros nouvellement substitués (à enregistrer).

    Pour chaque numéro n depuis 0, dans l'ordre, jusqu'au premier qu'on ne peut pas publier :
    - n déjà publié en 360p (`deja_substitues`) : reste en 360p ;
    - sinon, 480p reçu : 480p ;
    - sinon, si `avance` > 0 et que la suite continue du 360p compte au moins `avance` segments
      après n : 360p à la place, et n est nouvellement substitué ;
    - sinon : la liste s'arrête là (le 480p de n peut encore arriver à temps).
    `avance` = 0 désactive la substitution.
    """
    par_numero = {s.numero: s for s in principaux}
    suite_repli = suite_continue(repli)
    entrees: list[Entree] = []
    nouveaux: list[int] = []
    n = 0
    while True:
        if n in deja_substitues and n < len(suite_repli):
            entrees.append(Entree(suite_repli[n], repli=True))
        elif n in par_numero:
            entrees.append(Entree(par_numero[n]))
        elif avance > 0 and len(suite_repli) - (n + 1) >= avance:
            entrees.append(Entree(suite_repli[n], repli=True))
            nouveaux.append(n)
        else:
            return entrees, nouveaux
        n += 1


def texte_liste(
    entrees: list[Entree], *, nominale_s: int, dernier_segment: int | None, vod: bool = False
) -> str:
    """Texte d'une liste de variante à partir de ses entrées, numérotées 0, 1, 2…

    `#EXT-X-DISCONTINUITY` avant une entrée dont la reprise ou la variante d'origine diffère
    de la précédente : horodatages ou paramètres d'encodage changent (S0-3).
    """
    lignes = [
        "#EXTM3U",
        f"#EXT-X-VERSION:{VERSION_HLS}",
        f"#EXT-X-TARGETDURATION:{duree_cible([e.segment for e in entrees], nominale_s)}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        f"#EXT-X-PLAYLIST-TYPE:{'VOD' if vod else 'EVENT'}",
    ]
    precedente: Entree | None = None
    for entree in entrees:
        if precedente is not None and (
            entree.segment.reprise != precedente.segment.reprise
            or entree.repli != precedente.repli
        ):
            lignes.append("#EXT-X-DISCONTINUITY")
        lignes.append(f"#EXTINF:{entree.segment.duree_s:.3f},")
        lignes.append(entree.uri())
        precedente = entree
    if dernier_segment is not None and len(entrees) == dernier_segment + 1:
        lignes.append("#EXT-X-ENDLIST")
    return "\n".join(lignes) + "\n"


def liste_variante(
    segments: Iterable[SegmentHls], *, nominale_s: int, dernier_segment: int | None = None
) -> str:
    """Texte de `<variante>/index.m3u8`, sans substitution.

    `dernier_segment` vient de l'appel `fin` de l'Edge ; `None` tant que la vidéo continue.
    """
    entrees = [Entree(s) for s in suite_continue(segments)]
    return texte_liste(entrees, nominale_s=nominale_s, dernier_segment=dernier_segment)


def liste_complete_vod(
    segments: Iterable[SegmentHls], *, nominale_s: int, dernier_segment: int | None
) -> str | None:
    """Texte de `complet.m3u8` (VOD) si la fin est connue et tous les segments reçus, sinon None."""
    suite = suite_continue(segments)
    if not liste_complete(suite, dernier_segment):
        return None
    return texte_liste([Entree(s) for s in suite], nominale_s=nominale_s,
                       dernier_segment=dernier_segment, vod=True)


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
        lignes.append(f"{variante.nom}/{variante.liste}")
    return "\n".join(lignes) + "\n"

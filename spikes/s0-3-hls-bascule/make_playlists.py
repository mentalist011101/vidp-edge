"""S0-3 — Écrit les listes HLS de test à partir des segments 360p et 480p.

Usage :
    python make_playlists.py media/

Listes écrites dans media/ :
- control.m3u8 : la liste 480p telle quelle (témoin) ;
- substituted.m3u8 : la liste 480p où les 4e et 5e segments sont remplacés par les
  segments 360p correspondants, encadrés de marques #EXT-X-DISCONTINUITY.
La variante « liste qui grandit » (type EVENT) est servie par server.py à partir de ces
listes.
"""

from __future__ import annotations

import sys
from pathlib import Path

SUBSTITUTED = {3, 4}  # indices 0-based des segments remplacés (4e et 5e)


def read_segments(playlist: Path) -> tuple[list[str], list[tuple[str, str]]]:
    """Renvoie (lignes d'en-tête, [(ligne #EXTINF, nom du segment)])."""
    header, segments, pending = [], [], None
    for line in playlist.read_text().splitlines():
        if line.startswith("#EXTINF"):
            pending = line
        elif line and not line.startswith("#"):
            segments.append((pending, line))
        elif line.startswith("#EXT") and not line.startswith(("#EXT-X-ENDLIST",)):
            if not segments:
                header.append(line)
    return header, segments


def write(path: Path, header: list[str], entries: list[str]) -> None:
    path.write_text("\n".join([*header, *entries, "#EXT-X-ENDLIST", ""]))


def main() -> None:
    media = Path(sys.argv[1] if len(sys.argv) > 1 else "media")
    header, seg480 = read_segments(media / "480p" / "index.m3u8")
    _, seg360 = read_segments(media / "360p" / "index.m3u8")
    if len(seg480) != len(seg360):
        raise SystemExit("Les deux résolutions n'ont pas le même nombre de segments")

    control = [f"{inf}\n480p/{name}" for inf, name in seg480]
    substituted: list[str] = []
    for i, ((inf480, n480), (inf360, n360)) in enumerate(zip(seg480, seg360, strict=True)):
        if i in SUBSTITUTED:
            if i - 1 not in SUBSTITUTED:
                substituted.append("#EXT-X-DISCONTINUITY")
            substituted.append(f"{inf360}\n360p/{n360}")
        else:
            if i - 1 in SUBSTITUTED:
                substituted.append("#EXT-X-DISCONTINUITY")
            substituted.append(f"{inf480}\n480p/{n480}")

    write(media / "control.m3u8", header, control)
    write(media / "substituted.m3u8", header, substituted)
    print((media / "substituted.m3u8").read_text())


if __name__ == "__main__":
    main()

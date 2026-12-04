"""S0-3 — Serveur HTTP local : page de lecture, segments, et listes « qui grandissent ».

Usage :
    python server.py --port 8000

- /player.html et /media/... : fichiers statiques ;
- /event/<essai>/<liste>.m3u8 : la liste media/<liste>.m3u8 servie comme une liste EVENT
  qui grandit d'un segment toutes les 6 s (comme pendant le traitement), à partir de
  INITIAL segments au premier appel de cet essai ; ligne de fin quand tout est publié.
"""

from __future__ import annotations

import argparse
import re
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEGMENT_S = 6.0
INITIAL = 3  # segments déjà publiés quand le spectateur arrive

_first_seen: dict[str, float] = {}
_lock = threading.Lock()


def parse(playlist: str) -> tuple[list[str], list[list[str]]]:
    """Sépare l'en-tête et les entrées (chaque entrée : balises éventuelles + URI)."""
    header: list[str] = []
    entries: list[list[str]] = []
    current: list[str] = []
    for line in playlist.splitlines():
        if not line or line == "#EXT-X-ENDLIST":
            continue
        if line.startswith(("#EXTINF", "#EXT-X-DISCONTINUITY")):
            current.append(line)
        elif not line.startswith("#"):
            entries.append([*current, "/media/" + line])
            current = []
        elif not entries and not current:
            header.append(line)
    return header, entries


def event_playlist(run: str, name: str) -> str:
    with _lock:
        start = _first_seen.setdefault(run, time.monotonic())
    header, entries = parse((HERE / "media" / f"{name}.m3u8").read_text())
    shown = min(len(entries), INITIAL + int((time.monotonic() - start) // SEGMENT_S))
    header = [h for h in header if not h.startswith("#EXT-X-PLAYLIST-TYPE")]
    lines = [*header, "#EXT-X-PLAYLIST-TYPE:EVENT"]
    for entry in entries[:shown]:
        lines += entry
    if shown == len(entries):
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


class Handler(SimpleHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (nom imposé par http.server)
        m = re.fullmatch(r"/event/([\w-]+)/(\w+)\.m3u8", self.path.split("?")[0])
        if not m:
            return super().do_GET()
        body = event_playlist(m.group(1), m.group(2)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.apple.mpegurl")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:  # journal HTTP silencieux
        pass


def serve(port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(HERE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    serve(parser.parse_args().port)
    threading.Event().wait()

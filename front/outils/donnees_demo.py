"""Remplit un Cloud de développement avec des vidéos de démonstration, par l'API de réception F4.

Pour développer le front sans caméra ni Edge : trois vidéos (un direct à jour, un direct en
retard comme après une coupure du WAN, une vidéo traitée), de vrais segments HLS 360p et 480p
fabriqués par ffmpeg (mire et son), et des sous-titres (brouillons de l'Edge et versions
finales du Cloud). Les dates sont calculées depuis maintenant, pour des retards réalistes.

    docker compose -f docker-compose.dev.yml up -d postgres cloud
    uv run python front/outils/donnees_demo.py                  # Cloud sur http://localhost:8001
    uv run python front/outils/donnees_demo.py --cloud http://localhost:8000

Avec `--continu 30`, le premier direct reçoit un segment de plus toutes les 6 s pendant 3 min.

Rejouable : un envoi déjà reçu rend 200 ; relancer plus tard crée de nouvelles vidéos (le nom
porte la date de début).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

SEGMENT_S = 6.0
BLOC_S = 30.0
TAILLES = {"360p": "640x360", "480p": "854x480"}


def maintenant() -> datetime:
    return datetime.now(UTC)


def iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def fabriquer_segments(dossier: Path, nombre: int) -> dict[str, list[bytes]]:
    """Segments MPEG-TS de 6 s, image clé toutes les 2 s, horodatages continus (comme l'Edge)."""
    segments: dict[str, list[bytes]] = {}
    for variante, taille in TAILLES.items():
        motif = dossier / f"{variante}_%03d.ts"
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-nostdin", "-v", "error", "-y",  # noqa: S607
             "-f", "lavfi", "-i", f"testsrc2=size={taille}:rate=25",
             "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000",
             "-t", str(nombre * SEGMENT_S), "-c:v", "libx264", "-preset", "veryfast",
             "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "96k", "-f", "segment", "-segment_time", str(SEGMENT_S),
             "-segment_format", "mpegts", str(motif)],
            check=True,
        )
        segments[variante] = [(dossier / f"{variante}_{i:03d}.ts").read_bytes()
                              for i in range(nombre)]
    return segments


class Cloud:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def put(self, chemin: str, corps: bytes, entetes: dict[str, str]) -> int:
        requete = urllib.request.Request(  # noqa: S310  (URL donnée par la ligne de commande)
            f"{self.base}/api/v1/{chemin}", data=corps, method="PUT", headers=entetes)
        try:
            with urllib.request.urlopen(requete, timeout=30) as reponse:  # noqa: S310
                return reponse.status
        except urllib.error.HTTPError as e:
            raise SystemExit(f"PUT {chemin} : {e.code} {e.read().decode(errors='replace')}") from e

    def put_json(self, chemin: str, objet: dict) -> int:
        return self.put(chemin, json.dumps(objet).encode(), {"Content-Type": "application/json"})


def envoyer_segment(cloud: Cloud, segments: dict[str, list[bytes]], *, node: str, video: str,
                    debut: datetime, variante: str, n: int, reprise: int = 0) -> None:
    """Un segment comme l'envoyeur de l'Edge : empreinte, durée, position, reprise, production."""
    corps = segments[variante][n % len(segments[variante])]
    cloud.put(f"segments/{node}/{video}/{variante}/{n}", corps, {
        "Content-Type": "video/mp2t",
        "X-VidP-Sha256": hashlib.sha256(corps).hexdigest(),
        "X-VidP-Duree-S": str(SEGMENT_S), "X-VidP-Debut-S": str(n * SEGMENT_S),
        "X-VidP-Reprise": str(reprise),
        "X-VidP-Produit": iso(debut + timedelta(seconds=(n + 1) * SEGMENT_S)),
    })


def envoyer_video(cloud: Cloud, segments: dict[str, list[bytes]], *, node: str, flux: str,
                  titre: str, debut: datetime, nombre: int, fini: bool,
                  repliques: list[tuple[float, float, str, str]], langue: str,
                  finales_jusqu_a: int, sans_480p: frozenset[int] = frozenset(),
                  coupure_a: int | None = None) -> str:
    """Une vidéo : métadonnées, `nombre` segments 360p puis 480p, sous-titres, fin éventuelle.
    `repliques` : (début, fin, texte, langue) ; blocs < `finales_jusqu_a` en version finale.
    `sans_480p` : segments dont le 480p n'arrive pas (le Cloud bascule sur le 360p) ;
    `coupure_a` : la caméra redémarre à ce segment (nouvelle reprise)."""
    video = f"{flux}-{debut:%Y%m%d-%H%M%S}"
    cloud.put_json(f"videos/{node}/{video}", {
        "schema": 1, "node": node, "video": video, "titre": titre, "mode": "direct",
        "debut": iso(debut), "segment_s": SEGMENT_S, "bloc_audio_s": BLOC_S,
        "variantes": ["360p", "480p"], "audio": True,
    })
    for n in range(nombre):
        reprise = 1 if coupure_a is not None and n >= coupure_a else 0
        for variante in ("360p", "480p"):
            if variante == "480p" and n in sans_480p:
                continue
            envoyer_segment(cloud, segments, node=node, video=video, debut=debut,
                            variante=variante, n=n, reprise=reprise)
    blocs: dict[int, list[tuple[float, float, str, str]]] = {}
    for r in repliques:
        blocs.setdefault(int(r[0] // BLOC_S), []).append(r)
    for bloc, lignes in sorted(blocs.items()):
        versions = ["brouillon"] + (["finale"] if bloc < finales_jusqu_a else [])
        for version in versions:
            cloud.put_json(f"sous-titres/{node}/{video}/{bloc}", {
                "schema": 1, "node": node, "video": video, "bloc": bloc, "reprise": 0,
                "debut_s": bloc * BLOC_S, "duree_s": BLOC_S, "version": version,
                "modele": "small" if version == "brouillon" else "large-v3-turbo",
                "voix": True, "langue": langue, "proba_langue": 0.97, "incertain": False,
                "segments": [{"debut_s": d, "fin_s": f, "texte": t, "logprob": -0.3}
                             for d, f, t, _ in lignes],
                "produit": iso(debut + timedelta(seconds=(bloc + 1) * BLOC_S + 12)),
                "calcul_s": 9.5,
            })
    if fini:
        cloud.put_json(f"videos/{node}/{video}/fin", {
            "dernier_segment": nombre - 1,
            "fin": iso(debut + timedelta(seconds=nombre * SEGMENT_S + 1)),
        })
    return f"{node}/{video}"


HALL = [
    (1.2, 4.0, "Bonjour à tous, et bienvenue dans le hall de l'école.", "fr"),
    (4.6, 8.9, "Les inscriptions pour la journée portes ouvertes se font à l'accueil.", "fr"),
    (9.5, 13.8, "Merci de présenter votre badge à l'entrée de l'amphithéâtre.", "fr"),
    (15.0, 19.2, "La conférence sur le calcul à la périphérie commence dans dix minutes.", "fr"),
    (20.4, 24.1, "Le Wi-Fi invité est disponible, le code est affiché à l'accueil.", "fr"),
    (25.0, 29.4, "Pensez à couper le son de vos téléphones pendant les présentations.", "fr"),
    (31.0, 35.2, "Nous rappelons que le parking du bâtiment B est fermé aujourd'hui.", "fr"),
    (36.0, 40.5, "Les visites des laboratoires partent toutes les demi-heures.", "fr"),
    (41.8, 46.0, "Le premier groupe se retrouve devant l'escalier central.", "fr"),
    (47.2, 52.6, "Une collation sera servie dans la cour à partir de midi.", "fr"),
]
AMPHI = [
    (2.0, 6.5, "On commence par rappeler ce qu'est un nœud Edge.", "fr"),
    (7.0, 12.4, "Il reçoit le flux de la caméra, l'analyse sur place et garde l'original.", "fr"),
    (13.0, 18.8, "Seuls les extraits utiles partent vers le Cloud, si le réseau le permet.", "fr"),
    (19.5, 25.0, "Quand le lien est coupé, rien n'est perdu : tout attend dans le buffer.", "fr"),
]
CONFERENCE = [
    (0.8, 5.2, "Good morning everyone, thank you for joining this opening session.", "en"),
    (5.8, 10.9, "Today we will look at how video can be processed close to the camera.", "en"),
    (11.5, 16.0, "The edge node keeps the original and sends only what matters.", "en"),
    (16.8, 22.5, "When the network degrades, the system adapts instead of failing.", "en"),
    (23.0, 28.7, "Every claim in this talk is backed by a measurement.", "en"),
    (31.2, 36.0, "Let's start with the architecture on the next slide.", "en"),
    (36.8, 42.4, "Two edge nodes, one cloud, and an observation machine.", "en"),
    (43.0, 47.9, "The cloud stores the 360p and 480p versions and serves this page.", "en"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cloud", default="http://localhost:8001",
                        help="adresse du Cloud (défaut : Compose de dev)")
    parser.add_argument("--continu", type=int, default=0, metavar="N",
                        help="continuer le premier direct : N segments de plus, un toutes les 6 s")
    args = parser.parse_args()
    cloud = Cloud(args.cloud)
    with tempfile.TemporaryDirectory() as dossier:
        segments = fabriquer_segments(Path(dossier), 10 + args.continu)
    t = maintenant()  # après ffmpeg, pour des retards réalistes
    ids = [
        # Direct à jour : 60 s reçues, retard d'environ 8 s.
        envoyer_video(cloud, segments, node="edge-a", flux="cam1", titre="Caméra 1 · Hall d'entrée",
                      debut=t - timedelta(seconds=68), nombre=10, fini=False, repliques=HALL,
                      langue="fr", finales_jusqu_a=1, coupure_a=7),
        # Direct en retard (WAN dégradé) : 48 s reçues sur 20 min, des 480p manquants (le
        # Cloud publie le 360p à leur place), les deux derniers 480p encore attendus.
        envoyer_video(cloud, segments, node="edge-b", flux="cam2", titre="Caméra 2 · Amphithéâtre",
                      debut=t - timedelta(minutes=20), nombre=8, fini=False, repliques=AMPHI,
                      langue="fr", finales_jusqu_a=0, sans_480p=frozenset({3, 5, 6, 7})),
        # Vidéo traitée : fin reçue, sous-titres finaux.
        envoyer_video(cloud, segments, node="edge-a", flux="conf", titre="Conférence d'ouverture",
                      debut=t - timedelta(hours=3), nombre=10, fini=True, repliques=CONFERENCE,
                      langue="en", finales_jusqu_a=2),
    ]
    for i in ids:
        print(f"{args.cloud}/api/v1/videos/{i}", flush=True)
    # Le premier direct continue : un segment de plus toutes les 6 s, le 480p 2 s après le 360p.
    node, video = ids[0].split("/")
    debut = t - timedelta(seconds=68)
    for n in range(10, 10 + args.continu):
        time.sleep(SEGMENT_S - 2)
        envoyer_segment(cloud, segments, node=node, video=video, debut=debut, variante="360p",
                        n=n, reprise=1)
        time.sleep(2)
        envoyer_segment(cloud, segments, node=node, video=video, debut=debut, variante="480p",
                        n=n, reprise=1)


if __name__ == "__main__":
    main()

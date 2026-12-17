"""Test de bout en bout de la tranche minimale (issue #93, contrat section 11, étape 3).

Caméra simulée → Edge (découpeur, transcripteur, envoyeur) → Cloud (réception, PostgreSQL,
listes HLS), lancés par le Compose de développement, d'abord avec un Edge, puis avec les deux.
Le test vérifie qu'arrivent au Cloud des segments 360p et 480p, au moins un sous-titre et une
liste HLS lisible par ffprobe. Ce n'est pas une mesure : il ne chronomètre rien.

Lancement (Docker, docker compose, ffmpeg et ffprobe requis ; espeak-ng conseillé) :

    VIDP_E2E=1 uv run pytest tests/e2e -v

Variables :
- VIDP_E2E=1 : active le test (sinon il est ignoré, comme dans le job « Style et tests »).
- VIDP_E2E_BUILD=0 : ne reconstruit pas les images (déjà construites sous le nom du projet).
- VIDP_E2E_PROJET : nom du projet Compose (défaut vidp-e2e).
- VIDP_E2E_DELAI_S : attente maximale de chaque vérification (défaut 240 s).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2]
COMPOSE = RACINE / "docker-compose.dev.yml"
ACTIF = os.environ.get("VIDP_E2E") == "1"
PROJET = os.environ.get("VIDP_E2E_PROJET", "vidp-e2e")
CONSTRUIRE = os.environ.get("VIDP_E2E_BUILD", "1") != "0"
DELAI_S = float(os.environ.get("VIDP_E2E_DELAI_S", "240"))
CLOUD = "http://127.0.0.1:8001"  # port publié du Cloud dans le Compose de dev

# Vidéo de test : plus longue qu'un bloc audio (30 s), pour qu'au moins un bloc soit transcrit.
DUREE_VIDEO_S = 45
TEXTE = (
    "Bonjour, ceci est un essai de bout en bout du pipeline vidéo. "
    "La caméra simulée diffuse cette vidéo, l'Edge la découpe et la transcrit, "
    "puis le Cloud reçoit les segments et les sous-titres. "
)

pytestmark = pytest.mark.skipif(
    not ACTIF, reason="test de bout en bout : VIDP_E2E=1 pour le lancer (Docker requis)"
)


def lancer(commande: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
    """Commande sans shell, sortie capturée ; échoue avec la sortie d'erreur lisible."""
    resultat = subprocess.run(  # noqa: S603  (commande construite ici, pas d'entrée externe)
        commande, capture_output=True, text=True, check=False, **kwargs
    )
    if resultat.returncode != 0:
        raise AssertionError(
            f"échec ({resultat.returncode}) : {' '.join(commande)}\n{resultat.stderr[-4000:]}"
        )
    return resultat


@pytest.fixture(scope="module")
def videos(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """cam1.mp4 et cam2.mp4 : mire et voix synthétique, préparées comme une vraie source."""
    dossier = tmp_path_factory.mktemp("videos")
    brute = dossier / "brute.mp4"
    image = ["-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={DUREE_VIDEO_S}"]
    if shutil.which("espeak-ng"):
        voix = dossier / "voix.wav"
        lancer(["espeak-ng", "-v", "fr", "-s", "140", "-w", str(voix), TEXTE * 3])
        # Voix répétée jusqu'à la durée de la vidéo : chaque bloc de 30 s contient de la parole.
        son = ["-stream_loop", "-1", "-i", str(voix)]
    else:  # sans synthèse vocale : un son pur, le bloc est quand même transcrit (voix = false)
        son = ["-f", "lavfi", "-i", f"sine=frequency=440:duration={DUREE_VIDEO_S}"]
    lancer(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *image, *son,
            "-t", str(DUREE_VIDEO_S), "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(brute)])
    # Même chemin que nos vraies vidéos : conversion en flux de caméra (S1-a).
    lancer([str(RACINE / "camera" / "preparer_source.sh"), str(brute), str(dossier / "cam1.mp4")])
    shutil.copyfile(dossier / "cam1.mp4", dossier / "cam2.mp4")
    brute.unlink()
    return dossier


def noeud(node: str) -> str:
    """Nom d'Edge du Compose de dev, seul texte inséré dans les requêtes SQL du test."""
    assert node in ("edge-a", "edge-b"), node
    return node


@dataclass
class Tranche:
    """Un Compose de dev lancé pour un essai, et de quoi interroger le Cloud."""

    edges: tuple[str, ...]
    env: dict[str, str]

    def compose(self, *args: str) -> subprocess.CompletedProcess[str]:
        return lancer(["docker", "compose", "-p", PROJET, "-f", str(COMPOSE), *args],
                      env=self.env, cwd=RACINE, timeout=1800)

    def sql(self, requete: str) -> list[list[str]]:
        sortie = self.compose("exec", "-T", "postgres", "psql", "-U", "vidp", "-d", "vidp",
                              "-At", "-F", "|", "-c", requete).stdout
        return [ligne.split("|") for ligne in sortie.splitlines() if ligne]

    # Seul texte inséré dans les requêtes : un nom d'Edge vérifié par noeud().
    def video(self, node: str) -> str | None:
        n = noeud(node)
        lignes = self.sql(f"SELECT video FROM videos WHERE node = '{n}' ORDER BY id")  # noqa: S608
        return lignes[0][0] if lignes else None

    def segments(self, node: str) -> dict[str, int]:
        jointure = "segments s JOIN videos v ON v.id = s.video_id"
        n = noeud(node)
        requete = f"SELECT s.variante, count(*) FROM {jointure} WHERE v.node = '{n}'"  # noqa: S608
        return {variante: int(c) for variante, c in self.sql(requete + " GROUP BY s.variante")}

    def sous_titres(self, node: str) -> int:
        jointure = "sous_titres t JOIN videos v ON v.id = t.video_id"
        n = noeud(node)
        lignes = self.sql(f"SELECT count(*) FROM {jointure} WHERE v.node = '{n}'")  # noqa: S608
        return int(lignes[0][0])


def attendre(condition: Callable[[], bool], quoi: str) -> None:
    """Interroge jusqu'à ce que la condition soit vraie, ou échoue après DELAI_S."""
    limite = time.monotonic() + DELAI_S
    while time.monotonic() < limite:
        if condition():
            return
        time.sleep(3)
    raise AssertionError(f"au bout de {DELAI_S:.0f} s : {quoi}")


@pytest.fixture(scope="module", params=[("edge-a",), ("edge-a", "edge-b")],
                ids=["un-edge", "deux-edge"])
def tranche(request: pytest.FixtureRequest, videos: Path) -> Iterator[Tranche]:
    """Compose neuf par essai (caméra en lecture unique), arrêté et vidé à la fin."""
    env = {**os.environ, "CAMERA_VIDEOS_DIR": str(videos), "CAMERA_BOUCLE": "0"}
    t = Tranche(edges=request.param, env=env)
    t.compose("down", "-v", "--remove-orphans")
    construction = ["--build"] if CONSTRUIRE else ["--no-build"]
    try:
        t.compose("up", "-d", *construction, "--wait", "--wait-timeout", "300",
                  "postgres", "cloud", "camera", *t.edges)
        yield t
    finally:
        commande = ["docker", "compose", "-p", PROJET, "-f", str(COMPOSE),
                    "logs", "--no-color", "--tail", "60"]
        journaux = subprocess.run(  # noqa: S603  (liste d'arguments, sans shell)
            commande, capture_output=True, text=True, env=env, cwd=RACINE, check=False)
        print(journaux.stdout[-20000:])  # affiché par pytest si un test de l'essai échoue
        t.compose("down", "-v", "--remove-orphans")


def test_segments_360p_et_480p_arrivent(tranche: Tranche) -> None:
    for node in tranche.edges:
        attendre(lambda node=node: all(tranche.segments(node).get(v, 0) >= 1
                                       for v in ("360p", "480p")),
                 f"segments 360p et 480p de {node} au Cloud : {tranche.segments(node)}")


def test_liste_hls_lisible(tranche: Tranche) -> None:
    for node in tranche.edges:
        attendre(lambda node=node: tranche.video(node) is not None, f"vidéo de {node} connue")
        attendre(lambda node=node: tranche.segments(node).get("480p", 0) >= 1,
                 f"premier segment 480p de {node}")
        url = f"{CLOUD}/media/{node}/{tranche.video(node)}/maitre.m3u8"
        # ffprobe ouvre la liste maîtresse, puis chaque variante et son premier segment.
        sortie = lancer(["ffprobe", "-v", "error", "-select_streams", "v",
                         "-show_entries", "stream=height", "-of", "csv=p=0", url],
                        timeout=60).stdout
        hauteurs = {int(h) for h in sortie.split() if h.strip().isdigit()}
        assert {360, 480} <= hauteurs, f"{url} : hauteurs lues {sorted(hauteurs)}"


def test_sous_titre_arrive(tranche: Tranche) -> None:
    if not (RACINE / "edge" / "transcripteur.py").exists():
        pytest.xfail("transcripteur de l'Edge pas encore fusionné (issue #10, PR #73)")
    for node in tranche.edges:
        attendre(lambda node=node: tranche.sous_titres(node) >= 1,
                 f"au moins un sous-titre de {node} au Cloud")

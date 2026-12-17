"""Caméra simulée (B1, S1-1 ; contrat F1) : conversion des sources, flux RTSP, coupures.

- preparer_source.sh : une source HEVC 1080p verticale à 60 i/s (comme C6) devient du H.264
  ≤ 720p à 30 i/s, image clé toutes les 2 s, son AAC ; deux conversions donnent le même fichier.
- Intégration avec Docker : la caméra (image du Compose) rediffuse une mire en boucle ; le
  découpeur la lit en RTSP par TCP. Deux coupures : caméra arrêtée (connexion fermée), puis
  caméra muette (conteneur figé, connexion ouverte). Après chacune, le découpeur ouvre une
  reprise et la numérotation des segments continue sans trou ni doublon.

Ces tests tournent en temps réel (une caméra ne va pas plus vite) : environ 1 min 30.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from common.contrat import Descripteur, EtatDecoupeur, VideoMeta
from edge import decoupeur as module_decoupeur
from edge.decoupeur import ConfigDecoupeur, Decoupeur, lire_liste_blocs

RACINE = Path(__file__).resolve().parent.parent
CAMERA = RACINE / "camera"
PREPARER = CAMERA / "preparer_source.sh"

sans_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent")


def lancer(*cmd: str | Path, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 (liste d'arguments, sans shell)
        [str(c) for c in cmd], capture_output=True, text=True, timeout=timeout, check=True)


def flux(fichier: Path) -> list[dict]:
    sortie = lancer("ffprobe", "-v", "error", "-show_entries",
                    "stream=codec_type,codec_name,width,height,avg_frame_rate,has_b_frames,"
                    "sample_rate", "-of", "json", fichier).stdout
    return json.loads(sortie)["streams"]


def mire(chemin: Path, duree_s: int, taille: str, cadence: int, hevc: bool = False,
         son: bool = True) -> Path:
    video = (["-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=error"]
             if hevc else ["-c:v", "libx264", "-preset", "ultrafast"])
    entrees = ["-f", "lavfi", "-i", f"testsrc2=size={taille}:rate={cadence}:duration={duree_s}"]
    if son:
        entrees += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duree_s}"]
    lancer("ffmpeg", "-v", "error", "-y", *entrees, *video, "-pix_fmt", "yuv420p", chemin)
    return chemin


# --- Conversion des sources ----------------------------------------------------------------


@sans_ffmpeg
def test_source_hevc_1080p_verticale_convertie(tmp_path: Path) -> None:
    hevc = "libx265" in lancer("ffmpeg", "-hide_banner", "-encoders").stdout
    brute = mire(tmp_path / "brute.mp4", 5, "1920x1080", 60, hevc=hevc)
    # Téléphone tenu verticalement : image 1920×1080 avec une rotation de 90° à l'affichage.
    source = tmp_path / "source.mp4"
    lancer("ffmpeg", "-v", "error", "-y", "-display_rotation", "90", "-i", brute,
           "-c", "copy", source)

    lancer(PREPARER, source, tmp_path / "cam1.mp4")
    video, audio = flux(tmp_path / "cam1.mp4")
    assert video["codec_name"] == "h264"
    assert (video["width"], video["height"]) == (720, 1280)  # rotation appliquée, petit côté 720
    assert video["avg_frame_rate"] == "30/1"
    assert video["has_b_frames"] == 0
    assert (audio["codec_name"], audio["sample_rate"]) == ("aac", "48000")
    cles = lancer("ffprobe", "-v", "error", "-skip_frame", "nokey", "-select_streams", "v",
                  "-show_entries", "frame=pts_time", "-of", "csv=p=0",
                  tmp_path / "cam1.mp4").stdout.split()
    assert [round(float(t.strip(",")), 3) for t in cles] == [0.0, 2.0, 4.0]

    # Même fichier sur une machine à un seul cœur (taskset) : x264 a un nombre de fils fixe.
    un_coeur = ["taskset", "-c", "0"] if shutil.which("taskset") else []
    lancer(*un_coeur, PREPARER, source, tmp_path / "bis.mp4")
    assert (tmp_path / "cam1.mp4").read_bytes() == (tmp_path / "bis.mp4").read_bytes()
    assert not list(tmp_path.glob("*.tmp"))


@sans_ffmpeg
def test_petite_source_sans_son_ni_agrandie_ni_sonorisee(tmp_path: Path) -> None:
    source = mire(tmp_path / "source.mp4", 3, "640x360", 25, son=False)
    lancer(PREPARER, source, tmp_path / "sortie.mp4")
    [video] = flux(tmp_path / "sortie.mp4")
    assert (video["width"], video["height"], video["avg_frame_rate"]) == (640, 360, "25/1")


def test_entree_introuvable(tmp_path: Path) -> None:
    resultat = subprocess.run(  # noqa: S603
        [str(PREPARER), str(tmp_path / "absente.mp4"), str(tmp_path / "s.mp4")],
        capture_output=True, text=True, check=False)
    assert resultat.returncode != 0
    assert not (tmp_path / "s.mp4").exists()


# --- Caméra dans Docker + découpeur ---------------------------------------------------------


def image_camera() -> str:
    """Image de la caméra, lue dans le Compose : les tests utilisent exactement la même."""
    texte = (RACINE / "docker-compose.dev.yml").read_text()
    return re.search(r"^\s+image:\s*(bluenviron/mediamtx\S+)", texte, re.M).group(1)


def docker_disponible() -> str | None:
    """None si Docker et l'image sont là, sinon la raison de sauter les tests."""
    if shutil.which("docker") is None or shutil.which("ffmpeg") is None:
        return "docker ou ffmpeg absent"
    if subprocess.run(["docker", "info"], capture_output=True, check=False).returncode:  # noqa: S607
        return "démon Docker injoignable"
    image = image_camera()
    present = subprocess.run(["docker", "image", "inspect", image],  # noqa: S603, S607
                             capture_output=True, check=False).returncode == 0
    if not present and subprocess.run(["docker", "pull", "-q", image],  # noqa: S603, S607
                                      capture_output=True, check=False).returncode:
        return f"image {image} impossible à télécharger"
    return None


def port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def diffuse(url: str) -> bool:
    commande = ["ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-timeout", "2000000", url]
    return subprocess.run(commande, capture_output=True, check=False,  # noqa: S603
                          timeout=10).returncode == 0


def attendre(condition: Callable[[], bool], limite_s: float, message: str) -> None:
    fin = time.monotonic() + limite_s
    while not condition():
        assert time.monotonic() < fin, message
        time.sleep(0.3)


def segments_480p(racine: Path) -> list[Descripteur]:
    return sorted((Descripteur.model_validate_json(p.read_text())
                   for p in (racine / "a-envoyer").glob("*__480p.json")),
                  key=lambda d: d.numero)


@pytest.fixture(scope="module")
def camera(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[str, str]]:
    """Caméra lancée comme dans le Compose (non-root, lecture seule) ; rend (nom, URL)."""
    if raison := docker_disponible():
        pytest.skip(raison)
    videos = tmp_path_factory.mktemp("videos")
    videos.chmod(0o755)  # lisible par l'utilisateur 10001 du conteneur
    # Mire de 10 s préparée par le script : la boucle est franchie plusieurs fois.
    lancer(PREPARER, mire(videos / "brute.mp4", 10, "1280x720", 30), videos / "cam1.mp4")
    (videos / "cam1.mp4").chmod(0o644)
    nom, port = f"vidp-test-camera-{uuid.uuid4().hex[:8]}", port_libre()
    lancer("docker", "run", "-d", "--name", nom, "-p", f"127.0.0.1:{port}:8554",
           "--read-only", "--tmpfs", "/tmp",  # noqa: S108 (/tmp du conteneur)
           "--user", "10001", "--cap-drop", "ALL",
           "--security-opt", "no-new-privileges:true",
           "-v", f"{CAMERA / 'mediamtx.yml'}:/mediamtx.yml:ro", "-v", f"{CAMERA}:/camera:ro",
           "-v", f"{videos}:/videos:ro", image_camera())
    url = f"rtsp://127.0.0.1:{port}/cam1"
    try:
        attendre(lambda: diffuse(url), 30, "la caméra ne diffuse pas")
        yield nom, url
    finally:
        subprocess.run(["docker", "rm", "-f", nom], capture_output=True, check=False)  # noqa: S603, S607


def test_flux_conforme_a_f1(camera: tuple[str, str]) -> None:
    _, url = camera
    sortie = lancer("ffprobe", "-v", "error", "-rtsp_transport", "tcp", "-show_entries",
                    "stream=codec_type,codec_name,height", "-of", "json", url).stdout
    par_type = {f["codec_type"]: f for f in json.loads(sortie)["streams"]}
    assert par_type["video"]["codec_name"] == "h264"
    assert par_type["video"]["height"] <= 720
    assert par_type["audio"]["codec_name"] == "aac"


def test_decoupeur_reprend_apres_deux_coupures(
    camera: tuple[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nom, url = camera
    # Caméra muette : le découpeur abandonne au bout de 3 s au lieu de 10, pour un test court.
    monkeypatch.setattr(module_decoupeur, "SILENCE_SOURCE_S", 3)
    decoupeur = Decoupeur(ConfigDecoupeur(
        node="edge-a", flux="cam1", titre="Caméra 1", source=url, racine=tmp_path,
        scrutation_s=0.2, attente_max_s=2))
    arret = threading.Event()
    fil = threading.Thread(target=decoupeur.executer, args=(arret,))
    fil.start()

    def nouvelle_reprise(apres: int) -> Callable[[], bool]:
        """Au moins 2 segments d'une reprise plus récente que `apres` (une tentative pendant
        que la caméra redémarre peut ouvrir une reprise sans rien produire)."""
        return lambda: sum(d.reprise > apres for d in segments_480p(tmp_path)) >= 2

    def derniere_reprise() -> int:
        return max(d.reprise for d in segments_480p(tmp_path))

    try:
        attendre(nouvelle_reprise(-1), 40, "aucun segment reçu de la caméra")
        # Coupure 1 : caméra arrêtée puis relancée (connexion fermée par la caméra).
        avant = derniere_reprise()
        lancer("docker", "stop", "-t", "2", nom)
        time.sleep(3)
        lancer("docker", "start", nom)
        attendre(nouvelle_reprise(avant), 60, "pas de reprise après l'arrêt de la caméra")
        # Coupure 2 : caméra figée 12 s, connexion ouverte mais muette (comme un câble coupé).
        # ffmpeg abandonne entre 1 et 2 fois SILENCE_SOURCE_S après la dernière donnée reçue.
        avant = derniere_reprise()
        lancer("docker", "pause", nom)
        time.sleep(12)
        lancer("docker", "unpause", nom)
        attendre(nouvelle_reprise(avant), 60, "pas de reprise après la caméra muette")
    finally:
        arret.set()
        fil.join(timeout=30)
    assert not fil.is_alive()

    [video] = (tmp_path / "videos").iterdir()
    assert VideoMeta.model_validate_json((video / "video.json").read_text()).audio is True
    segments = segments_480p(tmp_path)
    assert [d.numero for d in segments] == list(range(len(segments)))  # ni trou ni doublon
    reprises = [d.reprise for d in segments]
    assert reprises == sorted(reprises) and len(set(reprises)) >= 3
    debuts = [d.debut_s for d in segments]
    assert debuts == sorted(debuts)  # les positions ne reculent jamais
    etat = EtatDecoupeur.model_validate_json((video / "etat.json").read_text())
    for avant, apres in zip(etat.reprises, etat.reprises[1:], strict=False):
        assert apres.premier_segment > avant.premier_segment
        assert apres.decalage_s >= avant.decalage_s
    # Original (4e sortie) : pour chaque reprise, ses morceaux couvrent sans trou tout ce que
    # couvrent les segments. Leurs bornes suivent les images clés de la caméra, pas celles
    # des segments : seule la couverture est garantie.
    for reprise in etat.reprises:
        morceaux = lire_liste_blocs(video / "original" / f"morceaux-r{reprise.reprise}.csv")
        dans_reprise = [d for d in segments if d.reprise == reprise.reprise]
        if not dans_reprise:
            continue
        assert morceaux and morceaux[0][1] == 0.0
        for (_, _, fin), (_, debut, _) in zip(morceaux, morceaux[1:], strict=False):
            assert debut - fin < 0.1  # pas de trou entre deux morceaux
        couvert = max(d.debut_s + d.duree_s for d in dans_reprise) - reprise.decalage_s
        assert morceaux[-1][2] >= couvert - 0.1
    # Descripteurs de l'original (#89) : numéros continus malgré les coupures, un par morceau.
    originaux = sorted((Descripteur.model_validate_json(p.read_text())
                        for p in (tmp_path / "originaux").glob("*.json")), key=lambda d: d.numero)
    assert [d.numero for d in originaux] == list(range(etat.prochain_original))
    for reprise in etat.reprises:
        numeros = [d.numero for d in originaux if d.reprise == reprise.reprise]
        assert numeros == sorted(numeros)
        assert not numeros or numeros[0] == reprise.premier_original

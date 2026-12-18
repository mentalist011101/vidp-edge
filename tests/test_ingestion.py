"""Ingestion des imports (S1-1) : une source par cas de la matrice, acceptée ou mise en quarantaine.

Les vidéos de la matrice (C1 webcam, C6 et C9 téléphone vertical) sont sur le Drive, hors du
dépôt : on fabrique ici, avec ffmpeg, des fichiers courts qui ont les mêmes caractéristiques
techniques (conteneur, codec, rotation, 10 bits, images/s variables…), plus les cas abîmés.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from common.fichiers import sha256
from edge.ingestion import (
    DOUBLON,
    ILLISIBLE,
    SANS_IMAGE,
    ConfigIngestion,
    Ingestion,
    Refus,
    choisir_flux,
    identifiant,
)

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)"
)

MIRE = "testsrc2=size={taille}:rate={images}:duration={duree}"
SON = "sine=frequency={frequence}:sample_rate=44100:duration={duree}"


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)  # noqa: S603, S607


def mire(taille: str = "320x180", images: int = 30, duree: float = 3) -> list[str]:
    return ["-f", "lavfi", "-i", MIRE.format(taille=taille, images=images, duree=duree)]


def son(frequence: int = 440, duree: float = 3) -> list[str]:
    return ["-f", "lavfi", "-i", SON.format(frequence=frequence, duree=duree)]


def sonde(fichier: Path) -> dict:
    sortie = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format",  # noqa: S607
         "-show_streams", str(fichier)], capture_output=True, text=True, check=True).stdout
    return json.loads(sortie)


def images_cles(fichier: Path) -> list[float]:
    sortie = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-select_streams", "v", "-skip_frame", "nokey",  # noqa: S607
         "-show_entries", "frame=pts_time", "-of", "csv=p=0", str(fichier)],
        capture_output=True, text=True, check=True).stdout
    return [float(ligne.strip(",")) for ligne in sortie.split()]


def fabriquer_sources(dossier: Path) -> dict[str, Path]:
    """Un fichier par cas ; le nom dit le cas."""
    d = dossier
    s = {}
    # C1 : webcam, H.264 + AAC en MP4, 720p.
    s["webcam"] = d / "webcam.mp4"
    ffmpeg(*mire("1280x720"), *son(), "-c:v", "libx264", "-preset", "ultrafast",
           "-c:a", "aac", "-shortest", str(s["webcam"]))
    # C6, C9 : téléphone vertical, HEVC 10 bits 1080p, rotation de 90° à l'affichage, MOV.
    brut = d / "brut-hevc.mov"
    ffmpeg(*mire("1920x1080"), *son(), "-c:v", "libx265", "-preset",
           "ultrafast", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1", "-x265-params",
           "log-level=error", "-c:a", "aac", "-shortest", str(brut))
    s["telephone"] = d / "Téléphone Vertical.MOV"
    ffmpeg("-display_rotation", "90", "-i", str(brut), "-c", "copy", str(s["telephone"]))
    # Images/s variables à 60 i/s (au-dessus du plafond de 30).
    s["vfr"] = d / "vfr.mkv"
    ffmpeg(*mire(images=60), "-vf", "setpts='PTS+0.02*sin(N)/TB'", "-fps_mode", "vfr",
           "-c:v", "libx264", "-preset", "ultrafast", str(s["vfr"]))
    # Deux pistes son, la seconde marquée par défaut.
    s["deux-pistes"] = d / "deux-pistes.mkv"
    ffmpeg(*mire(), *son(440), *son(1000), "-map", "0:v", "-map", "1:a", "-map", "2:a",
           "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
           "-disposition:a:0", "0", "-disposition:a:1", "default", str(s["deux-pistes"]))
    # Sans piste son (cas S1-7).
    s["sans-son"] = d / "sans-son.mp4"
    ffmpeg(*mire(), "-c:v", "libx264", "-preset", "ultrafast", str(s["sans-son"]))
    # Entrelacé (caméscope), MPEG-2 en MPEG-TS.
    s["entrelace"] = d / "entrelace.ts"
    ffmpeg(*mire("720x576", images=25), *son(), "-c:v", "mpeg2video", "-flags",
           "+ilme+ildct", "-top", "1", "-c:a", "mp2", "-shortest", str(s["entrelace"]))
    # Anamorphosé : 720×576 affiché en 16:9.
    s["anamorphose"] = d / "anamorphose.mp4"
    ffmpeg(*mire("720x576", images=25), "-vf", "setsar=64/45", "-c:v", "libx264",
           "-preset", "ultrafast", str(s["anamorphose"]))
    # WebM VP9 + Opus.
    s["webm"] = d / "navigateur.webm"
    ffmpeg(*mire(), *son(), "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8",
           "-c:a", "libopus", "-shortest", str(s["webm"]))
    # MKV coupé au premier tiers (copie interrompue) : l'en-tête annonce 6 s, le début se lit.
    entier = d / "entier.mkv"
    ffmpeg(*mire(duree=6), *son(duree=6), "-c:v", "libx264", "-preset", "ultrafast",
           "-c:a", "aac", "-shortest", str(entier))
    s["mkv-coupe"] = d / "mkv-coupe.mkv"
    s["mkv-coupe"].write_bytes(entier.read_bytes()[: entier.stat().st_size // 3])
    # MP4 coupé avant son index (moov à la fin) : illisible.
    s["mp4-coupe"] = d / "mp4-coupe.mp4"
    s["mp4-coupe"].write_bytes(s["webcam"].read_bytes()[: s["webcam"].stat().st_size // 2])
    # Son seul, et MP3 avec pochette : pas d'image à traiter.
    s["son-seul"] = d / "son-seul.m4a"
    ffmpeg(*son(), "-c:a", "aac", str(s["son-seul"]))
    pochette = d / "pochette.png"
    ffmpeg(*mire(duree=1), "-frames:v", "1", str(pochette))
    s["mp3-pochette"] = d / "mp3-pochette.mp3"
    ffmpeg(*son(), "-i", str(pochette), "-map", "0:a", "-map", "1:v", "-c:a", "libmp3lame",
           "-c:v", "png", "-disposition:v", "attached_pic", str(s["mp3-pochette"]))
    # Pas une vidéo du tout.
    s["vide"] = d / "vide.mp4"
    s["vide"].write_bytes(b"")
    s["aleatoire"] = d / "aleatoire.avi"
    s["aleatoire"].write_bytes(os.urandom(50_000))
    return s


ATTENDU = {
    "webcam": "acceptes", "telephone": "acceptes", "vfr": "acceptes",
    "deux-pistes": "acceptes", "sans-son": "acceptes", "entrelace": "acceptes",
    "anamorphose": "acceptes", "webm": "acceptes", "mkv-coupe": "acceptes",
    "mp4-coupe": ILLISIBLE, "son-seul": SANS_IMAGE, "mp3-pochette": SANS_IMAGE,
    "vide": ILLISIBLE, "aleatoire": ILLISIBLE,
}


SOURCES_SANS_SON = {"sans-son", "vfr", "anamorphose"}


@pytest.fixture(scope="module")
def ingere(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Path]]:
    """Toutes les sources déposées ensemble, puis une seule scrutation."""
    sources = fabriquer_sources(tmp_path_factory.mktemp("sources"))
    racine = tmp_path_factory.mktemp("imports")
    ingestion = Ingestion(ConfigIngestion(racine=racine, stabilite_s=0, fils=2))
    dossiers = {}
    for cas, source in sources.items():
        ident = identifiant(source.name, sha256(source))
        shutil.copy(source, racine / "entree" / source.name)
        dossiers[cas] = ident
    assert ingestion.scruter() == len(sources)
    resultats = {}
    for cas, ident in dossiers.items():
        [dossier] = [p for p in (racine / "acceptes").iterdir() if p.name == ident] or \
            [p for p in (racine / "quarantaine").iterdir() if p.name == ident]
        resultats[cas] = dossier
    return racine, resultats


def lire(dossier: Path, nom: str) -> dict:
    return json.loads((dossier / nom).read_text())


def video_de(fichier: Path) -> dict:
    return next(f for f in sonde(fichier)["streams"] if f["codec_type"] == "video")


def test_chaque_cas_accepte_ou_en_quarantaine(ingere: tuple[Path, dict[str, Path]]) -> None:
    racine, resultats = ingere
    obtenu = {cas: ("acceptes" if d.parent.name == "acceptes" else lire(d, "raison.json")["raison"])
              for cas, d in resultats.items()}
    assert obtenu == ATTENDU
    assert not list((racine / "entree").iterdir())
    assert not list((racine / "en-cours").iterdir())


def test_bilan_compte_les_quarantaines(ingere: tuple[Path, dict[str, Path]]) -> None:
    racine, _ = ingere
    bilan = json.loads((racine / "bilan.json").read_text())
    assert bilan["acceptes"] == 9 and bilan["incomplets"] == 1
    assert bilan["quarantaine"] == 5
    assert bilan["raisons"] == {ILLISIBLE: 3, SANS_IMAGE: 2}


def test_source_gardee_intacte(ingere: tuple[Path, dict[str, Path]]) -> None:
    _, resultats = ingere
    for dossier in resultats.values():
        nom = "ingestion.json" if dossier.parent.name == "acceptes" else "raison.json"
        depot = lire(dossier, nom)["depot"]
        [source] = dossier.glob("source.*")
        assert (source.stat().st_size, sha256(source)) == (depot["octets"], depot["sha256"])


@pytest.mark.parametrize("cas", [c for c, r in ATTENDU.items() if r == "acceptes"])
def test_format_interne(ingere: tuple[Path, dict[str, Path]], cas: str) -> None:
    """H.264 8 bits sans images B, ≤ 30 i/s fixes, pixels carrés, images clés toutes les 2 s."""
    _, resultats = ingere
    sortie = resultats[cas] / "normalise.mp4"
    v = video_de(sortie)
    assert (v["codec_name"], v["pix_fmt"], v["has_b_frames"]) == ("h264", "yuv420p", 0)
    assert v["r_frame_rate"] == v["avg_frame_rate"]
    num, den = map(int, v["r_frame_rate"].split("/"))
    assert num / den <= 30
    assert v.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1")
    assert min(v["width"], v["height"]) <= 720
    assert v["width"] % 2 == 0 and v["height"] % 2 == 0
    assert images_cles(sortie)[:2] == pytest.approx([0.0, 2.0], abs=0.05)
    sons = [f for f in sonde(sortie)["streams"] if f["codec_type"] == "audio"]
    if cas in SOURCES_SANS_SON:
        assert not sons
    else:
        assert [(a["codec_name"], a["sample_rate"], a["channels"]) for a in sons] == \
            [("aac", "48000", 2)]


def test_telephone_vertical_tourne_et_reduit(ingere: tuple[Path, dict[str, Path]]) -> None:
    _, resultats = ingere
    v = video_de(resultats["telephone"] / "normalise.mp4")
    assert (v["width"], v["height"]) == (720, 1280)
    assert not any("rotation" in d for d in v.get("side_data_list", []))
    source = lire(resultats["telephone"], "ingestion.json")["source"]["video"]
    # Signe de la rotation : selon la version de ffprobe.
    assert (source["codec"], abs(source["rotation"]), source["pixels"]) == \
        ("hevc", 90, "yuv420p10le")
    # Nom avec accents et espaces : identifiant en [a-z0-9-].
    assert resultats["telephone"].name.startswith("telephone-vertical-")


def test_images_s_plafonnees(ingere: tuple[Path, dict[str, Path]]) -> None:
    _, resultats = ingere
    assert video_de(resultats["vfr"] / "normalise.mp4")["r_frame_rate"] == "30/1"
    assert video_de(resultats["webcam"] / "normalise.mp4")["r_frame_rate"] == "30/1"
    assert video_de(resultats["entrelace"] / "normalise.mp4")["r_frame_rate"] == "25/1"


def test_piste_son_par_defaut(ingere: tuple[Path, dict[str, Path]]) -> None:
    _, resultats = ingere
    assert lire(resultats["deux-pistes"], "ingestion.json")["source"]["audio"]["piste"] == 2


def test_entrelace_et_anamorphose(ingere: tuple[Path, dict[str, Path]]) -> None:
    _, resultats = ingere
    v = video_de(resultats["entrelace"] / "normalise.mp4")
    assert v.get("field_order", "progressive") == "progressive"
    v = video_de(resultats["anamorphose"] / "normalise.mp4")
    assert (v["width"], v["height"]) == (1024, 576)  # 720 × 64/45, affiché en 16:9


def test_fichier_coupe_garde_ce_qui_se_lit(ingere: tuple[Path, dict[str, Path]]) -> None:
    _, resultats = ingere
    rapport = lire(resultats["mkv-coupe"], "ingestion.json")
    assert rapport["incomplet"] is True
    assert 0 < rapport["sortie"]["duree_s"] < 0.9 * 6
    assert rapport["avertissements"]  # « File ended prematurely » gardé pour qui regarde
    assert not lire(resultats["webcam"], "ingestion.json")["incomplet"]


def test_doublon_en_quarantaine(tmp_path: Path, ingere: tuple[Path, dict[str, Path]]) -> None:
    racine, resultats = ingere
    ingestion = Ingestion(ConfigIngestion(racine=tmp_path, stabilite_s=0, fils=2))
    source = resultats["sans-son"] / "source.mp4"
    for nom in ("a.mp4", "b.mp4"):
        shutil.copy(source, tmp_path / "entree" / nom)
        ingestion.scruter()
    assert len(list((tmp_path / "acceptes").iterdir())) == 1
    [quarantaine] = (tmp_path / "quarantaine").iterdir()
    assert lire(quarantaine, "raison.json")["raison"] == DOUBLON


def test_fichier_en_cours_de_copie_attendu(tmp_path: Path) -> None:
    ingestion = Ingestion(ConfigIngestion(racine=tmp_path, stabilite_s=3600))
    (tmp_path / "entree" / "copie.mp4").write_bytes(b"debut")
    (tmp_path / "entree" / "autre.mp4.part").write_bytes(b"x")
    (tmp_path / "entree" / ".cache").write_bytes(b"x")
    assert ingestion.fichiers_prets() == []
    ingestion = Ingestion(ConfigIngestion(racine=tmp_path, stabilite_s=0))
    assert [p.name for p in ingestion.fichiers_prets()] == ["copie.mp4"]


def test_reprise_apres_arret_pendant_un_traitement(tmp_path: Path) -> None:
    travail = tmp_path / "en-cours" / "film-0123456789ab"
    travail.mkdir(parents=True)
    (travail / "source.mp4").write_bytes(b"contenu")
    (travail / "depot.json").write_text(json.dumps({"nom": "Film.mp4"}))
    (travail / "normalise.mp4.tmp").write_bytes(b"moitie")
    (tmp_path / "entree").mkdir()
    (tmp_path / "entree" / "Film.mp4").write_bytes(b"autre")  # même nom déposé entre-temps
    Ingestion(ConfigIngestion(racine=tmp_path))
    assert not list((tmp_path / "en-cours").iterdir())
    fichiers = {p.name: p.read_bytes() for p in (tmp_path / "entree").iterdir()}
    assert fichiers == {"Film.mp4": b"autre", "Film-1.mp4": b"contenu"}


def test_choix_des_flux_sans_ffmpeg() -> None:
    sonde_ = {"format": {"duration": "12.5"}, "streams": [
        {"index": 0, "codec_type": "video", "disposition": {"attached_pic": 1}},
        {"index": 1, "codec_type": "audio", "disposition": {"default": 0}},
        {"index": 2, "codec_type": "video", "disposition": {"attached_pic": 0}},
        {"index": 3, "codec_type": "audio", "disposition": {"default": 1}},
    ]}
    choix = choisir_flux(sonde_)
    assert (choix.video["index"], choix.audio["index"], choix.duree_s) == (2, 3, 12.5)
    with pytest.raises(Refus) as refus:
        choisir_flux({"format": {}, "streams": [{"index": 0, "codec_type": "audio"}]})
    assert refus.value.raison == SANS_IMAGE


def test_identifiant() -> None:
    assert identifiant("Vidéo d'été 2026.MOV", "ab" * 32) == "video-d-ete-2026-abababababab"
    assert identifiant("___.mp4", "cd" * 32) == "import-cdcdcdcdcdcd"

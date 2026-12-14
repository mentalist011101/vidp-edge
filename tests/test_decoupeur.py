"""Découpeur (S1-2) avec la mire de ffmpeg : durées, descripteurs, numérotation après coupure.

La mire est encodée plus vite que le temps réel (sans -re) : quelques secondes par test.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from pathlib import Path

import pytest

from common.contrat import Descripteur, EtatDecoupeur, VideoMeta
from common.fichiers import sha256
from edge.decoupeur import ConfigDecoupeur, Decoupeur, lire_liste_blocs, lire_liste_hls

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)"
)


def config(racine: Path, source: str) -> ConfigDecoupeur:
    return ConfigDecoupeur(node="edge-a", flux="cam1", titre="Mire", source=source,
                           racine=racine, temps_reel=False, scrutation_s=0.1)


def descripteurs(racine: Path, file: str) -> list[Descripteur]:
    return [Descripteur.model_validate_json(p.read_text())
            for p in sorted((racine / file).glob("*.json"))]


def elements(racine: Path, type_: str, variante: str) -> list[Descripteur]:
    tous = descripteurs(racine, "a-envoyer") + descripteurs(racine, "a-transcrire")
    return sorted((d for d in tous if d.type == type_ and d.variante == variante),
                  key=lambda d: d.numero)


@pytest.fixture(scope="module")
def deux_reprises(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Une vidéo de 65 s, ffmpeg s'arrête, puis reprend pour 13 s (redémarrage complet)."""
    racine = tmp_path_factory.mktemp("buffer")
    assert Decoupeur(config(racine, "mire:65")).executer_reprise() == 0
    # Nouvel objet : comme après un redémarrage du conteneur, tout est relu sur le disque.
    assert Decoupeur(config(racine, "mire:13")).executer_reprise() == 0
    return racine


def test_une_seule_video_pour_les_deux_reprises(deux_reprises: Path) -> None:
    videos = list((deux_reprises / "videos").iterdir())
    assert len(videos) == 1
    meta = VideoMeta.model_validate_json((videos[0] / "video.json").read_text())
    assert meta.audio is True
    [d] = [d for d in descripteurs(deux_reprises, "a-envoyer") if d.type == "video"]
    assert d.cle == f"edge-a/{meta.video}/-/-"


@pytest.mark.parametrize("variante", ["360p", "480p"])
def test_segments_numerotes_sans_trou_ni_doublon(deux_reprises: Path, variante: str) -> None:
    segments = elements(deux_reprises, "segment", variante)
    # 65 s = 10 × 6 s + 5 s ; 13 s = 2 × 6 s + 1 s.
    assert [d.numero for d in segments] == list(range(14))
    assert [d.reprise for d in segments] == [0] * 11 + [1] * 3
    assert [d.duree_s for d in segments] == [6.0] * 10 + [5.0, 6.0, 6.0, 1.0]
    debuts = [d.debut_s for d in segments]
    assert debuts == sorted(debuts)
    assert segments[11].debut_s == 65.0  # la reprise commence où la précédente s'est arrêtée


def test_durees_extinf_de_6_secondes(deux_reprises: Path) -> None:
    [video] = (deux_reprises / "videos").iterdir()
    durees = [d for _, d in lire_liste_hls(video / "480p" / "index-r0.m3u8")]
    assert durees[:-1] == [6.0] * 10


def test_blocs_audio_de_30_secondes(deux_reprises: Path) -> None:
    [video] = (deux_reprises / "videos").iterdir()
    assert [(round(a, 3), round(b, 3)) for _, a, b in lire_liste_blocs(
        video / "audio" / "blocs-r0.csv")] == [(0.0, 30.0), (30.0, 60.0), (60.0, 65.0)]
    blocs = elements(deux_reprises, "audio", "audio")
    assert [d.numero for d in blocs] == [0, 1, 2, 3]
    assert [d.debut_s for d in blocs] == [0.0, 30.0, 60.0, 65.0]
    assert [d.duree_s for d in blocs] == [30.0, 30.0, 5.0, 13.0]
    assert all(d.numero is not None for d in descripteurs(deux_reprises, "a-transcrire"))


def test_descripteurs_valides_et_empreintes_justes(deux_reprises: Path) -> None:
    for d in descripteurs(deux_reprises, "a-envoyer") + descripteurs(deux_reprises,
                                                                     "a-transcrire"):
        fichier = deux_reprises / d.fichier
        assert fichier.stat().st_size == d.octets
        assert sha256(fichier) == d.sha256


def test_etat_apres_deux_reprises(deux_reprises: Path) -> None:
    [video] = (deux_reprises / "videos").iterdir()
    etat = EtatDecoupeur.model_validate_json((video / "etat.json").read_text())
    assert (etat.prochain_segment, etat.prochain_bloc, etat.fin_s) == (14, 4, 78.0)
    assert [(r.premier_segment, r.premier_bloc, r.decalage_s) for r in etat.reprises] == [
        (0, 0, 0.0), (11, 3, 65.0)]


def test_arret_demande_pendant_un_flux_sans_fin(tmp_path: Path) -> None:
    """Flux continu : l'arrêt est demandé, ffmpeg termine proprement, rien n'est perdu."""
    decoupeur = Decoupeur(config(tmp_path, "mire"))
    arret = threading.Event()
    fil = threading.Thread(target=decoupeur.executer, args=(arret,))
    fil.start()
    limite = time.monotonic() + 60
    while len(list((tmp_path / "a-envoyer").glob("*__480p.json"))) < 3:
        assert time.monotonic() < limite, "aucun segment produit"
        time.sleep(0.2)
    arret.set()
    fil.join(timeout=20)
    assert not fil.is_alive()
    segments = elements(tmp_path, "segment", "480p")
    assert [d.numero for d in segments] == list(range(len(segments)))
    etat = json.loads(next((tmp_path / "videos").iterdir()).joinpath("etat.json").read_text())
    assert etat["prochain_segment"] == len(segments)


def test_source_injoignable(tmp_path: Path) -> None:
    decoupeur = Decoupeur(config(tmp_path, str(tmp_path / "absent.mp4")))
    assert decoupeur.executer_reprise() is None
    assert not list((tmp_path / "videos").iterdir())

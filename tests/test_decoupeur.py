"""Découpeur (S1-2) avec la mire de ffmpeg : durées, descripteurs, numérotation après coupure.

La mire est encodée plus vite que le temps réel (sans -re) : quelques secondes par test.
"""

from __future__ import annotations

import json
import shutil
import subprocess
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


# --- Original (4e sortie, #85) ---------------------------------------------------------------


def nombre_images(*fichiers: Path) -> int:
    """Images vidéo de fichiers mis bout à bout (paquets comptés, sans décoder)."""
    entree = "concat:" + "|".join(str(f) for f in fichiers) if len(fichiers) > 1 else fichiers[0]
    sortie = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-select_streams", "v", "-count_packets",  # noqa: S607
         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", str(entree)],
        capture_output=True, text=True, check=True).stdout
    return int(sortie.split()[0].strip(","))  # un flux TS est listé deux fois (programme)


@pytest.fixture(scope="module")
def source_fichier(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Vidéo de 20 s comme une caméra : H.264 sans images B, image clé toutes les 2 s, AAC."""
    fichier = tmp_path_factory.mktemp("source") / "cam1.mp4"
    subprocess.run(  # noqa: S603
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",  # noqa: S607
         "testsrc2=size=1280x720:rate=30:duration=20", "-f", "lavfi", "-i",
         "sine=frequency=440:duration=20", "-c:v", "libx264", "-preset", "ultrafast",
         "-g", "60", "-keyint_min", "60", "-bf", "0", "-c:a", "aac", str(fichier)],
        check=True)
    return fichier


@pytest.fixture(scope="module")
def original_deux_reprises(tmp_path_factory: pytest.TempPathFactory,
                           source_fichier: Path) -> Path:
    racine = tmp_path_factory.mktemp("buffer")
    for _ in range(2):  # deux lancements de ffmpeg sur la même vidéo, comme après une coupure
        assert Decoupeur(config(racine, str(source_fichier))).executer_reprise() == 0
    return racine


def test_original_aligne_sur_les_segments(original_deux_reprises: Path) -> None:
    [video] = (original_deux_reprises / "videos").iterdir()
    morceaux = lire_liste_blocs(video / "original" / "morceaux-r0.csv")
    bornes = [debut for _, debut, _ in morceaux] + [morceaux[-1][2]]
    # Images clés toutes les 2 s : morceaux de 6 s, mêmes bornes que les segments 360p et 480p,
    # à moins d'une image près (la copie garde le délai de démarrage de l'AAC, ≈ 23 ms ici).
    segments = [d for d in elements(original_deux_reprises, "segment", "480p") if d.reprise == 0]
    attendu = [d.debut_s for d in segments] + [20.0]
    assert bornes == pytest.approx(attendu, abs=0.05)
    assert [nom for nom, _, _ in morceaux] == [f"orig_{i:06d}.ts" for i in range(4)]


def test_original_sans_perte_d_image(original_deux_reprises: Path, source_fichier: Path) -> None:
    [video] = (original_deux_reprises / "videos").iterdir()
    for reprise in (0, 1):
        noms = [nom for nom, _, _ in lire_liste_blocs(
            video / "original" / f"morceaux-r{reprise}.csv")]
        assert nombre_images(*(video / "original" / n for n in noms)) == \
            nombre_images(source_fichier) == 600


def test_original_rien_n_est_ecrase_a_la_reprise(original_deux_reprises: Path) -> None:
    [video] = (original_deux_reprises / "videos").iterdir()
    fichiers = sorted(p.name for p in (video / "original").glob("*.ts"))
    # Numéros continus : la reprise 1 commence où la reprise 0 s'est arrêtée (#89).
    assert fichiers == [f"orig_{i:06d}.ts" for i in range(8)]


def test_pas_d_original_pour_la_mire(deux_reprises: Path) -> None:
    [video] = (deux_reprises / "videos").iterdir()
    assert not list((video / "original").iterdir())
    assert not list((deux_reprises / "originaux").iterdir())
    etat = EtatDecoupeur.model_validate_json((video / "etat.json").read_text())
    assert etat.prochain_original == 0


def test_un_descripteur_par_morceau_d_original(original_deux_reprises: Path) -> None:
    racine = original_deux_reprises
    [video] = (racine / "videos").iterdir()
    etat = EtatDecoupeur.model_validate_json((video / "etat.json").read_text())
    assert etat.prochain_original == 8
    assert [r.premier_original for r in etat.reprises] == [0, 4]
    originaux = sorted(descripteurs(racine, "originaux"), key=lambda d: d.numero)
    assert [d.numero for d in originaux] == list(range(8))
    assert [d.reprise for d in originaux] == [0] * 4 + [1] * 4
    for d in originaux:
        assert (d.type, d.variante) == ("original", "original")
        assert d.cle == f"edge-a/{video.name}/{d.numero}/original"
        fichier = racine / d.fichier
        assert fichier == video / "original" / f"orig_{d.numero:06d}.ts"
        assert (d.octets, d.sha256) == (fichier.stat().st_size, sha256(fichier))
    # Bornes : liste de ffmpeg plus le décalage de la reprise, sans trou dans chaque reprise.
    for reprise in etat.reprises:
        morceaux = [d for d in originaux if d.reprise == reprise.reprise]
        assert morceaux[0].debut_s == pytest.approx(reprise.decalage_s, abs=0.05)
        for a, b in zip(morceaux, morceaux[1:], strict=False):
            assert b.debut_s == pytest.approx(a.debut_s + a.duree_s, abs=0.002)
    # Jamais envoyés : rien dans les files de l'envoyeur ni du transcripteur.
    assert not [d for d in descripteurs(racine, "a-envoyer") + descripteurs(racine, "a-transcrire")
                if d.type == "original"]


def test_original_ni_republie_ni_renumerote(original_deux_reprises: Path, tmp_path: Path) -> None:
    """Relecture après un arrêt brutal : etat.json en retard, morceau supprimé par le buffer."""
    racine = tmp_path / "buffer"
    shutil.copytree(original_deux_reprises, racine)
    [video] = (racine / "videos").iterdir()
    # Le buffer a traité le morceau 2 : fichier et descripteur supprimés (D4).
    [d2] = [d for d in descripteurs(racine, "originaux") if d.numero == 2]
    (racine / d2.fichier).unlink()
    (racine / "originaux" / d2.nom_fichier()).unlink()
    # Arrêt entre le dépôt des descripteurs et l'écriture de etat.json : compteur en retard.
    etat = EtatDecoupeur.model_validate_json((video / "etat.json").read_text())
    en_retard = etat.model_copy(update={"prochain_original": 3})
    (video / "etat.json").write_text(en_retard.model_dump_json(by_alias=True))
    avant = sorted(p.name for p in (racine / "originaux").iterdir())
    decoupeur = Decoupeur(config(racine, "inutile"))
    decoupeur.ouvrir_video(audio=True)
    for reprise in decoupeur.etat.reprises:
        assert decoupeur.scruter(reprise) == 0
    assert sorted(p.name for p in (racine / "originaux").iterdir()) == avant
    assert decoupeur.etat.prochain_original == 8
    relu = EtatDecoupeur.model_validate_json((video / "etat.json").read_text())
    assert relu.prochain_original == 8


def test_panne_de_l_original_puis_reprise_du_direct(
    tmp_path: Path, source_fichier: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Sortie de l'original en panne (dossier disparu) : le direct repart, sans trou.

    Selon la version, ffmpeg continue les autres sorties (6.1) ou s'arrête entièrement (8.x) ;
    dans le second cas, le découpeur le relance (nouvelle reprise, dossier recréé). Ce test
    vérifie ce que le découpeur garantit dans les deux cas.
    """
    decoupeur = Decoupeur(ConfigDecoupeur(
        node="edge-a", flux="cam1", titre="Caméra 1", source=str(source_fichier),
        racine=tmp_path, temps_reel=True, scrutation_s=0.1, attente_max_s=1))
    arret = threading.Event()
    fil = threading.Thread(target=decoupeur.executer, args=(arret,))
    fil.start()
    try:
        limite = time.monotonic() + 30
        while not list((tmp_path / "videos").glob("*/original/orig_000001.ts")):
            assert time.monotonic() < limite, "aucun morceau d'original"
            time.sleep(0.1)
        video = next((tmp_path / "videos").iterdir())
        shutil.rmtree(video / "original")
        panne = max((d.debut_s for d in elements(tmp_path, "segment", "480p")), default=0.0)
        # Le direct doit encore produire au moins deux segments après la panne.
        limite = time.monotonic() + 40
        while sum(d.debut_s > panne for d in elements(tmp_path, "segment", "480p")) < 2:
            assert time.monotonic() < limite, "le direct ne repart pas après la panne"
            time.sleep(0.2)
    finally:
        arret.set()
        fil.join(timeout=30)
    assert not fil.is_alive()
    segments = elements(tmp_path, "segment", "480p")
    assert [d.numero for d in segments] == list(range(len(segments)))
    # La panne se voit : ffmpeg relancé (nouvelle reprise, 8.x) ou avertissement (6.1).
    relance = any(d.reprise > 0 for d in segments)
    alerte = any(r.getMessage() == "original en retard ou en panne" for r in caplog.records)
    assert relance or alerte


# --- Traitement « cloud » : baseline Cloud-only (#117, contrat section 7) ---------------------


def config_cloud(racine: Path, source: str) -> ConfigDecoupeur:
    return ConfigDecoupeur(node="edge-a", flux="cam1", titre="Cam", source=source, racine=racine,
                           temps_reel=False, scrutation_s=0.1, traitement="cloud")


def test_traitement_invalide_refuse(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="traitement"):
        ConfigDecoupeur(node="edge-a", flux="cam1", titre="x", source="mire", racine=tmp_path,
                        traitement="hybride")


@pytest.fixture(scope="module")
def cloud_deux_reprises(tmp_path_factory: pytest.TempPathFactory, source_fichier: Path) -> Path:
    racine = tmp_path_factory.mktemp("buffer")
    for _ in range(2):  # deux lancements de ffmpeg sur la même vidéo, comme après une coupure
        assert Decoupeur(config_cloud(racine, str(source_fichier))).executer_reprise() == 0
    return racine


def test_cloud_seul_l_original_est_garde(cloud_deux_reprises: Path,
                                         source_fichier: Path) -> None:
    racine = cloud_deux_reprises
    [video] = (racine / "videos").iterdir()
    meta = VideoMeta.model_validate_json((video / "video.json").read_text())
    assert meta.traitement == "cloud" and meta.variantes == ["360p", "480p"]
    # Ni 360p, ni 480p, ni audio : rien n'est réencodé ni transcrit sur l'Edge.
    for dossier in ("360p", "480p", "audio"):
        assert not list((video / dossier).glob("*.*")), dossier
    assert not list((racine / "a-transcrire").iterdir())
    # L'original recopié sans perte d'image, morceaux numérotés sans trou sur les deux reprises.
    assert sorted(p.name for p in (video / "original").glob("*.ts")) == \
        [f"orig_{i:06d}.ts" for i in range(8)]
    for reprise in (0, 1):
        noms = [n for n, _, _ in lire_liste_blocs(video / "original" / f"morceaux-r{reprise}.csv")]
        assert nombre_images(*(video / "original" / n for n in noms)) == \
            nombre_images(source_fichier)


def test_cloud_les_morceaux_partent_par_a_envoyer(cloud_deux_reprises: Path) -> None:
    racine = cloud_deux_reprises
    [video] = (racine / "videos").iterdir()
    assert not list((racine / "originaux").iterdir())
    envoyes = descripteurs(racine, "a-envoyer")
    assert [d.type for d in envoyes].count("video") == 1
    morceaux = sorted((d for d in envoyes if d.type == "original"), key=lambda d: d.numero)
    assert [d.numero for d in morceaux] == list(range(8))
    assert all(d.variante == "original" and d.cle == f"edge-a/{video.name}/{d.numero}/original"
               for d in morceaux)
    etat = EtatDecoupeur.model_validate_json((video / "etat.json").read_text())
    # Fin de la vidéo tenue par l'original : la 2e reprise commence après la 1re (20 s).
    assert etat.reprises[1].decalage_s == pytest.approx(20.0, abs=0.1)
    assert etat.fin_s == pytest.approx(40.0, abs=0.1)
    assert morceaux[4].debut_s == pytest.approx(20.0, abs=0.1)


def test_cloud_la_mire_est_encodee_comme_une_camera(tmp_path: Path) -> None:
    assert Decoupeur(config_cloud(tmp_path, "mire:13")).executer_reprise() == 0
    morceaux = [d for d in descripteurs(tmp_path, "a-envoyer") if d.type == "original"]
    assert len(morceaux) >= 2
    assert sum(d.duree_s for d in morceaux) == pytest.approx(13.0, abs=0.2)


# --- Fin de la vidéo (PUT …/fin, contrat section 7) -------------------------------------------


def test_source_finie_deduite_de_la_source(tmp_path: Path) -> None:
    def finie(source: str, **kw) -> bool:
        return ConfigDecoupeur(node="edge-a", flux="cam1", titre="x", source=source,
                               racine=tmp_path, **kw).finie
    assert finie("mire:13") and finie(str(tmp_path / "cam1.mp4"))
    assert not finie("mire") and not finie("rtsp://camera:8554/cam1")
    assert finie("rtsp://camera:8554/cam1", source_finie=True)  # CAMERA_BOUCLE=0
    assert not finie("mire:13", source_finie=False)


def executer_jusqu_au_repos(decoupeur: Decoupeur) -> threading.Thread:
    arret = threading.Event()
    fil = threading.Thread(target=decoupeur.executer, args=(arret,), daemon=True)
    fil.start()
    limite = time.monotonic() + 60
    while not decoupeur.terminee:
        assert time.monotonic() < limite and fil.is_alive(), "vidéo jamais terminée"
        time.sleep(0.1)
    time.sleep(0.5)  # au repos : plus aucun lancement de ffmpeg
    assert fil.is_alive()
    arret.set()
    fil.join(timeout=5)
    assert not fil.is_alive()
    return fil


def test_source_finie_la_video_se_termine_sans_relance(tmp_path: Path) -> None:
    """Mire de 13 s : fin.json une fois, ffmpeg n'est pas relancé (il rejouerait la source)."""
    decoupeur = Decoupeur(config(tmp_path, "mire:13"))
    executer_jusqu_au_repos(decoupeur)
    [video] = (tmp_path / "videos").iterdir()
    fin = json.loads((video / "fin.json").read_text())
    assert fin["dernier_segment"] == 2  # 13 s : segments 0, 1 et 2
    assert fin["fin"].endswith("Z")
    assert not (video / "ffmpeg-r1.log").exists()
    # Redémarrage du conteneur : même vidéo, toujours terminée, rien n'est relancé ni réécrit.
    redemarre = Decoupeur(config(tmp_path, "mire:13"))
    executer_jusqu_au_repos(redemarre)
    assert [p.name for p in (tmp_path / "videos").iterdir()] == [video.name]
    assert json.loads((video / "fin.json").read_text()) == fin
    assert redemarre.terminer() == fin  # idempotent : le même corps à chaque envoi
    # Un seul descripteur « fin », dans la file d'envoi, qui désigne fin.json.
    [d] = [d for d in descripteurs(tmp_path, "a-envoyer") if d.type == "fin"]
    assert (d.cle, d.variante, d.fichier) == (f"edge-a/{video.name}/-/fin", "fin",
                                              f"videos/{video.name}/fin.json")
    assert d.sha256 == sha256(video / "fin.json") and d.produit == fin["fin"]
    # Arrêt brutal entre fin.json et son descripteur : il est redéposé, à l'identique.
    (tmp_path / "a-envoyer" / d.nom_fichier()).unlink()
    assert redemarre.terminer() == fin
    assert [x for x in descripteurs(tmp_path, "a-envoyer") if x.type == "fin"] == [d]


def test_cloud_dernier_segment_est_le_dernier_morceau_de_l_original(tmp_path: Path) -> None:
    decoupeur = Decoupeur(config_cloud(tmp_path, "mire:13"))
    executer_jusqu_au_repos(decoupeur)
    morceaux = [d.numero for d in descripteurs(tmp_path, "a-envoyer") if d.type == "original"]
    [video] = (tmp_path / "videos").iterdir()
    assert json.loads((video / "fin.json").read_text())["dernier_segment"] == max(morceaux)


def test_flux_continu_jamais_termine(tmp_path: Path) -> None:
    """« mire » (comme une caméra en boucle) : pas de fin, même quand ffmpeg finit sans erreur."""
    decoupeur = Decoupeur(config(tmp_path, "mire"))
    assert not decoupeur.cfg.finie
    assert Decoupeur(config(tmp_path, "mire:7")).executer_reprise() == 0
    assert not list((tmp_path / "videos").glob("*/fin.json"))

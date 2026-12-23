"""Importeur (#113) : un fichier accepté par l'ingestion devient une vidéo `imp-<id>`.

Les fichiers sont fabriqués par ffmpeg au format de sortie de l'ingestion (H.264, image clé
toutes les 2 s, AAC), et lus sans temps réel, sauf pour simuler un arrêt en cours de fichier.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest
from prometheus_client import REGISTRY

from common.contrat import Descripteur, VideoMeta
from edge.decoupeur import ConfigDecoupeur, Decoupeur, entree_ffmpeg
from edge.importeur import FAIT, ConfigImporteur, Importeur, jauge_buffer, nom_video

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None, reason="ffmpeg absent (apt install ffmpeg)"
)

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
IDENT = "vacances-plage-0123456789ab"
VIDEO = nom_video(IDENT)


def accepter(imports: Path, duree_s: int, ident: str = IDENT) -> Path:
    """Fait ce que fait l'ingestion pour un fichier accepté (edge/ingestion.py)."""
    dossier = imports / "acceptes" / ident
    dossier.mkdir(parents=True)
    subprocess.run(  # noqa: S603
        [FFMPEG, "-nostdin", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30:duration={duree_s}",
         "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={duree_s}",
         "-c:v", "libx264", "-preset", "veryfast", "-bf", "0", "-g", "60",
         "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest",
         str(dossier / "normalise.mp4")], check=True)
    (dossier / "source.mov").write_bytes(b"fichier tel que depose")
    (dossier / "ingestion.json").write_text(json.dumps({
        "schema": 1, "id": ident, "depot": {"nom": "Vacances à la plage.mov"}}))
    return dossier


def importeur(tmp_path: Path, temps_reel: bool = False) -> Importeur:
    return Importeur(ConfigImporteur(imports=tmp_path / "imports", buffer=tmp_path / "buffer",
                                     node="edge-a", temps_reel=temps_reel, attente_s=0.1))


def descripteurs(racine: Path, file: str) -> list[Descripteur]:
    return [Descripteur.model_validate_json(p.read_text())
            for p in sorted((racine / file).glob("*.json"))]


def segments_480p(buffer: Path) -> list[Descripteur]:
    return sorted((d for d in descripteurs(buffer, "a-envoyer")
                   if d.type == "segment" and d.variante == "480p"), key=lambda d: d.numero)


def test_fichier_accepte_devient_une_video_import(tmp_path: Path) -> None:
    dossier = accepter(tmp_path / "imports", 20)
    imp = importeur(tmp_path)
    assert imp.a_decouper() == [dossier]
    assert imp.decouper(dossier, threading.Event())
    buffer = tmp_path / "buffer"
    meta = VideoMeta.model_validate_json((buffer / "videos" / VIDEO / "video.json").read_text())
    assert (meta.video, meta.mode, meta.titre, meta.audio) == (
        VIDEO, "import", "Vacances à la plage.mov", True)
    segs = segments_480p(buffer)
    assert [d.numero for d in segs] == list(range(len(segs)))
    assert sum(d.duree_s for d in segs) == pytest.approx(20, abs=0.1)
    assert all(d.video == VIDEO for d in descripteurs(buffer, "a-envoyer"))
    blocs = descripteurs(buffer, "a-transcrire")
    assert [d.numero for d in blocs] == [0]  # 20 s : un bloc audio, plus court que 30 s
    assert descripteurs(buffer, "originaux") == []  # l'original est le fichier déposé
    assert (dossier / "source.mov").read_bytes() == b"fichier tel que depose"
    fait = json.loads((dossier / FAIT).read_text())
    assert fait["video"] == VIDEO and fait["fin_s"] == pytest.approx(20, abs=0.1)
    assert imp.a_decouper() == []
    # Vidéo terminée : corps du PUT …/fin, dernier segment = dernier numéro publié.
    fin = json.loads((buffer / "videos" / VIDEO / "fin.json").read_text())
    assert fin["dernier_segment"] == segs[-1].numero


def test_reprise_apres_arret_sans_trou_ni_doublon(tmp_path: Path) -> None:
    """Arrêt en cours de fichier, puis redémarrage : la découpe repart à fin_s."""
    dossier = accepter(tmp_path / "imports", 24)
    arret = threading.Event()
    minuteur = threading.Timer(9, arret.set)
    minuteur.start()
    try:
        assert not importeur(tmp_path, temps_reel=True).decouper(dossier, arret)
    finally:
        minuteur.cancel()
    buffer = tmp_path / "buffer"
    avant = segments_480p(buffer)
    assert 0 < len(avant) < 4 and not (dossier / FAIT).exists()
    assert importeur(tmp_path).decouper(dossier, threading.Event())  # nouveau processus
    segs = segments_480p(buffer)
    assert [d.numero for d in segs] == list(range(len(segs)))
    for precedent, suivant in zip(segs, segs[1:], strict=False):
        assert suivant.debut_s == pytest.approx(precedent.debut_s + precedent.duree_s, abs=0.05)
    assert segs[-1].debut_s + segs[-1].duree_s == pytest.approx(24, abs=0.1)
    assert {d.reprise for d in segs} == {0, 1}


def test_reprise_d_un_import_cherche_la_position(tmp_path: Path) -> None:
    cfg = ConfigDecoupeur(node="edge-a", flux=VIDEO, titre="t", source="/f.mp4",
                          racine=tmp_path, mode="import", video=VIDEO, original=False)
    assert entree_ffmpeg(cfg, True, 12.0).arguments[-4:] == ["-ss", "12.000", "-i", "/f.mp4"]
    assert "-ss" not in entree_ffmpeg(cfg, True).arguments
    decoupeur = Decoupeur(cfg)
    decoupeur.ouvrir_video(audio=True)
    decoupeur._nouvelle_reprise()
    decoupeur.etat.fin_s = 12.0
    assert decoupeur._nouvelle_reprise().decalage_s == 12.0  # pas le temps écoulé


def test_fichier_illisible_laisse_de_cote(tmp_path: Path) -> None:
    dossier = accepter(tmp_path / "imports", 2)
    (dossier / "normalise.mp4").write_bytes(b"pas une video")
    imp = Importeur(ConfigImporteur(imports=tmp_path / "imports", buffer=tmp_path / "buffer",
                                    node="edge-a", essais_max=2, attente_s=0.01))
    assert not imp.decouper(dossier, threading.Event())
    assert imp.a_decouper() == []  # jusqu'au redémarrage
    assert (dossier / "normalise.mp4").exists() and not (dossier / FAIT).exists()


def test_dossier_incomplet_ignore(tmp_path: Path) -> None:
    (tmp_path / "imports" / "acceptes" / "en-ecriture").mkdir(parents=True)
    assert importeur(tmp_path).a_decouper() == []


def ecrire_jauge(buffer: Path, jauge: float) -> None:
    """Ce qu'écrit l'envoyeur (edge/paliers.py, etat-buffer.json)."""
    buffer.mkdir(parents=True, exist_ok=True)
    (buffer / "etat-buffer.json").write_text(json.dumps({"palier": 0, "jauge": jauge}))


def test_pause_des_imports_avec_hysteresis(tmp_path: Path) -> None:
    imp = importeur(tmp_path)
    buffer = tmp_path / "buffer"
    assert jauge_buffer(buffer) == 0.0 and not imp.en_pause()  # pas encore d'état
    pauses = REGISTRY.get_sample_value("vidp_edge_imports_pauses_total") or 0.0
    attendu = [(0.45, False), (0.5, True), (0.4, True), (0.31, True), (0.3, False), (0.45, False)]
    for jauge, pause in attendu:
        ecrire_jauge(buffer, jauge)
        assert imp.en_pause() is pause, jauge
    assert REGISTRY.get_sample_value("vidp_edge_imports_pauses_total") - pauses == 1
    (buffer / "etat-buffer.json").write_text("{tronqué")
    assert jauge_buffer(buffer) == 0.0


def test_seuils_incoherents_refuses(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ConfigImporteur(imports=tmp_path, buffer=tmp_path, node="edge-a",
                        pause_jauge=0.3, reprise_jauge=0.5)


def test_buffer_plein_met_l_import_en_pause_puis_il_reprend_sans_trou(tmp_path: Path) -> None:
    """D4 : la lecture du fichier s'arrête pendant que le buffer est plein, puis reprend à fin_s.

    Buffer plein dès le départ : rien n'est produit ; allégé, la découpe commence ; plein de
    nouveau en cours de fichier : ffmpeg est arrêté, sans échec compté ; allégé : reprise.
    """
    dossier = accepter(tmp_path / "imports", 18)
    buffer = tmp_path / "buffer"
    imp = Importeur(ConfigImporteur(imports=tmp_path / "imports", buffer=buffer, node="edge-a",
                                    temps_reel=True, attente_s=0.1, scrutation_s=0.2,
                                    essais_max=1))
    ecrire_jauge(buffer, 0.9)
    resultat: list[bool] = []
    arret = threading.Event()
    fil = threading.Thread(target=lambda: resultat.append(imp.decouper(dossier, arret)),
                           daemon=True)
    fil.start()
    try:
        _pause_puis_reprise(fil, buffer)
    finally:
        arret.set()  # un échec ne laisse pas ffmpeg tourner
        fil.join(15)
    assert resultat == [True] and (dossier / FAIT).exists()
    segs = segments_480p(buffer)
    assert [d.numero for d in segs] == list(range(len(segs)))
    for precedent, suivant in zip(segs, segs[1:], strict=False):
        assert suivant.debut_s == pytest.approx(precedent.debut_s + precedent.duree_s, abs=0.05)
    assert segs[-1].debut_s + segs[-1].duree_s == pytest.approx(18, abs=0.1)
    assert {d.reprise for d in segs} == {0, 1}


def _pause_puis_reprise(fil: threading.Thread, buffer: Path) -> None:
    fil.join(1.5)
    assert fil.is_alive() and segments_480p(buffer) == []  # rien de produit
    ecrire_jauge(buffer, 0.1)
    fil.join(8)
    ecrire_jauge(buffer, 0.9)  # en cours de fichier
    fil.join(3)
    arretes = len(segments_480p(buffer))
    assert fil.is_alive() and 0 < arretes < 3
    fil.join(2)
    assert len(segments_480p(buffer)) == arretes  # en pause : plus rien de produit
    ecrire_jauge(buffer, 0.1)
    fil.join(60)
    assert not fil.is_alive()

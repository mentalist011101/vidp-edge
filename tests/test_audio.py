"""Tests de l'encodage des blocs audio en Opus (#116, partie Edge de S3-1)."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest

from common.contrat import Descripteur
from common.fichiers import ecrire_json, sha256
from common.ids import EventId
from edge.audio import ConfigAudio, EncodeurAudio, commande_opus

NODE, VIDEO = "edge-a", "cam1-20261222-090000"
FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
avec_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg absent (apt install ffmpeg)")


def bloc_wav(racine: Path, numero: int, dossier: str = "a-transcrire",
             produit: str = "2026-12-22T09:00:30.000Z", duree_s: float = 30.0,
             fichier_present: bool = True) -> Descripteur:
    """Bloc WAV de 16 kHz mono et son descripteur, comme le découpeur (B2)."""
    wav = racine / "videos" / VIDEO / "audio" / f"blk_{numero:06d}.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    if fichier_present:
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",  # noqa: S607
             f"sine=frequency=440:duration={duree_s}:sample_rate=16000", "-ac", "1",
             str(wav)], check=True)
    else:
        wav.write_bytes(b"")
    d = Descripteur(
        type="audio", cle=EventId(NODE, VIDEO, numero, "audio").key(), node=NODE, video=VIDEO,
        numero=numero, variante="audio", reprise=0,
        fichier=wav.relative_to(racine).as_posix(), octets=wav.stat().st_size,
        sha256=sha256(wav), debut_s=30.0 * numero, duree_s=duree_s, produit=produit)
    if not fichier_present:
        wav.unlink()
    ecrire_json(racine / dossier / d.nom_fichier(), d)
    return d


def sonder(fichier: Path) -> dict:
    sortie = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-show_entries",  # noqa: S607
         "stream=codec_name,channels:format=format_name,duration", "-of", "json", str(fichier)],
        capture_output=True, text=True, check=True).stdout
    return json.loads(sortie)


def test_commande_opus_mono_24_kbits() -> None:
    c = commande_opus("ffmpeg", Path("a.wav"), Path("a.opus.tmp"), 24)
    assert c[c.index("-c:a") + 1] == "libopus" and c[c.index("-b:a") + 1] == "24k"
    assert c[c.index("-ac") + 1] == "1" and c[c.index("-f") + 1] == "ogg"
    assert c[-1] == "a.opus.tmp"


@avec_ffmpeg
def test_bloc_encode_en_opus_et_publie(tmp_path: Path) -> None:
    wav = bloc_wav(tmp_path, 2)
    e = EncodeurAudio(ConfigAudio(racine=tmp_path))
    assert e.passe() == 1
    [publie] = list((tmp_path / "a-envoyer").glob("*.json"))
    d = Descripteur.model_validate_json(publie.read_bytes())
    assert (d.type, d.variante, d.numero, d.reprise) == ("audio", "opus", 2, 0)
    assert d.cle == f"{NODE}/{VIDEO}/2/opus" and publie.name == d.nom_fichier()
    assert (d.debut_s, d.duree_s) == (60.0, 30.0)
    opus = tmp_path / d.fichier
    assert d.fichier == f"videos/{VIDEO}/audio/blk_000002.opus"
    assert d.sha256 == sha256(opus) and d.octets == opus.stat().st_size
    assert not list(opus.parent.glob("*.tmp"))
    info = sonder(opus)
    assert info["streams"] == [{"codec_name": "opus", "channels": 1}]
    assert info["format"]["format_name"] == "ogg"
    assert float(info["format"]["duration"]) == pytest.approx(30.0, abs=0.1)
    assert d.octets < (tmp_path / wav.fichier).stat().st_size / 4  # bien plus léger que le WAV
    # Le WAV reste où il était : ce bloc ne dépend pas du transcripteur et ne déplace rien.
    assert (tmp_path / "a-transcrire" / wav.nom_fichier()).exists()
    assert e.passe() == 0  # déjà publié


@avec_ffmpeg
def test_blocs_deja_transcrits_et_ordre_de_production(tmp_path: Path) -> None:
    bloc_wav(tmp_path, 1, "transcrit", produit="2026-12-22T09:01:00.000Z", duree_s=2)
    bloc_wav(tmp_path, 0, "transcrit", produit="2026-12-22T09:00:30.000Z", duree_s=2)
    bloc_wav(tmp_path, 2, "a-transcrire", produit="2026-12-22T09:01:30.000Z", duree_s=2)
    e = EncodeurAudio(ConfigAudio(racine=tmp_path))
    assert [d.numero for d in e.a_encoder()] == [0, 1, 2]
    assert e.passe() == 3


@avec_ffmpeg
def test_pas_de_reencodage_apres_envoi(tmp_path: Path) -> None:
    wav = bloc_wav(tmp_path, 0, "transcrit", duree_s=2)
    e = EncodeurAudio(ConfigAudio(racine=tmp_path))
    e.passe()
    nom = EncodeurAudio.nom_opus(wav)
    (tmp_path / "a-envoyer" / nom).rename(tmp_path / "envoye" / nom)  # confirmé par le Cloud
    assert EncodeurAudio(ConfigAudio(racine=tmp_path)).a_encoder() == []


@avec_ffmpeg
def test_tmp_laisse_par_un_arret_est_reecrit(tmp_path: Path) -> None:
    wav = bloc_wav(tmp_path, 0, duree_s=2)
    tmp = tmp_path / "videos" / VIDEO / "audio" / "blk_000000.opus.tmp"
    tmp.write_bytes(b"moitie")
    EncodeurAudio(ConfigAudio(racine=tmp_path)).passe()
    assert not tmp.exists()
    assert (tmp_path / "a-envoyer" / EncodeurAudio.nom_opus(wav)).exists()


@avec_ffmpeg
def test_wav_absent_journalise_les_autres_continuent(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    bloc_wav(tmp_path, 0, fichier_present=False)
    bloc_wav(tmp_path, 1, duree_s=2)
    (tmp_path / "a-transcrire" / "abime.json").write_text("{")
    e = EncodeurAudio(ConfigAudio(racine=tmp_path))
    from prometheus_client import REGISTRY

    def compte(resultat: str) -> float:  # métriques S4-1 b (#143)
        return REGISTRY.get_sample_value("vidp_edge_blocs_opus_total",
                                         {"resultat": resultat}) or 0.0

    avant = compte("encode"), compte("echec")
    with caplog.at_level(logging.ERROR, logger="edge.audio"):
        assert e.passe() == 1
    assert (compte("encode") - avant[0], compte("echec") - avant[1]) == (1, 1)
    assert any(r.message == "bloc audio non encodé" and r.segment == 0 for r in caplog.records)
    assert e.passe() == 0  # le bloc raté n'est pas retenté avant le redémarrage


def test_ffmpeg_en_echec(tmp_path: Path) -> None:
    (tmp_path / "videos" / VIDEO / "audio").mkdir(parents=True)
    wav = tmp_path / "videos" / VIDEO / "audio" / "blk_000000.wav"
    wav.write_bytes(b"pas du son")
    d = Descripteur(
        type="audio", cle=EventId(NODE, VIDEO, 0, "audio").key(), node=NODE, video=VIDEO,
        numero=0, variante="audio", reprise=0, fichier=wav.relative_to(tmp_path).as_posix(),
        octets=10, sha256=sha256(wav), debut_s=0, duree_s=30, produit="2026-12-22T09:00:30.000Z")
    e = EncodeurAudio(ConfigAudio(racine=tmp_path, ffmpeg="false"))
    with pytest.raises(ValueError, match="ffmpeg"):
        e.encoder(d)
    assert not list((tmp_path / "a-envoyer").glob("*.json"))
    assert not list(wav.parent.glob("*.opus*"))

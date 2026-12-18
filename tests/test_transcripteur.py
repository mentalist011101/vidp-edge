"""Transcripteur de l'Edge (B3, S1-3), testé seul avec des descripteurs audio déposés à la main.

Le vrai modèle n'est pas chargé ici : un faux moteur rend des résultats connus. Seule la
détection de voix de MoteurWhisper est testée en vrai, sur un bloc silencieux (le VAD est
livré avec faster-whisper, sans téléchargement).
"""

from __future__ import annotations

import json
import threading
import time
import wave
from pathlib import Path

import pytest

from common.contrat import Descripteur, SousTitres
from common.fichiers import ecrire_json, sha256
from common.ids import EventId
from edge.decoupeur import ConfigDecoupeur, Decoupeur
from edge.transcripteur import ConfigTranscripteur, Resultat, Transcripteur

VIDEO = "cam1-20261214-090000"


class FauxMoteur:
    nom = "faux"

    def __init__(self, resultats: dict[str, Resultat] | None = None) -> None:
        self.resultats = resultats or {}
        self.appels: list[str] = []

    def transcrire(self, wav: Path) -> Resultat:
        self.appels.append(wav.name)
        return self.resultats.get(wav.name, Resultat(voix=False))


def ecrire_wav(chemin: Path, secondes: float) -> None:
    """WAV 16 kHz mono 16 bits, silencieux."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(chemin), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(b"\x00\x00" * int(16000 * secondes))


def deposer_bloc(racine: Path, numero: int, debut_s: float, produit: str,
                 reprise: int = 0) -> Path:
    """Fait ce que fait le découpeur pour un bloc audio : WAV, puis descripteur."""
    wav = racine / "videos" / VIDEO / "audio" / f"blk_{numero:06d}.wav"
    ecrire_wav(wav, 1.0)
    d = Descripteur(
        type="audio", cle=EventId("edge-a", VIDEO, numero, "audio").key(), node="edge-a",
        video=VIDEO, numero=numero, variante="audio", reprise=reprise,
        fichier=wav.relative_to(racine).as_posix(), octets=wav.stat().st_size,
        sha256=sha256(wav), debut_s=debut_s, duree_s=30.0, produit=produit,
    )
    chemin = racine / "a-transcrire" / d.nom_fichier()
    ecrire_json(chemin, d)
    return chemin


def transcripteur(racine: Path, moteur: FauxMoteur) -> Transcripteur:
    return Transcripteur(ConfigTranscripteur(racine=racine, scrutation_s=0.05), moteur)


def test_bloc_avec_voix(tmp_path: Path) -> None:
    moteur = FauxMoteur({"blk_000002.wav": Resultat(
        voix=True, langue="fr", proba_langue=0.97,
        segments=[(0.42, 3.1, "Bonjour, je m'appelle Ida.", -0.3141)],
    )})
    chemin = deposer_bloc(tmp_path, 2, 60.0, "2026-12-14T09:01:00.000Z")
    st = transcripteur(tmp_path, moteur).traiter(chemin)

    assert st is not None
    fichier = tmp_path / "videos" / VIDEO / "st" / "blk_000002.json"
    lu = SousTitres.model_validate_json(fichier.read_text())
    assert lu == st
    assert (lu.bloc, lu.reprise, lu.debut_s, lu.duree_s) == (2, 0, 60.0, 30.0)
    assert (lu.version, lu.modele, lu.voix, lu.langue) == ("brouillon", "faux", True, "fr")
    assert [(s.debut_s, s.fin_s, s.logprob) for s in lu.segments] == [(60.42, 63.1, -0.314)]
    assert lu.calcul_s >= 0

    d = Descripteur.model_validate_json(
        (tmp_path / "a-envoyer" / f"edge-a__{VIDEO}__2__st.json").read_text())
    assert (d.type, d.variante, d.numero, d.debut_s) == ("st", "st", 2, 60.0)
    assert d.sha256 == sha256(fichier) and d.octets == fichier.stat().st_size
    assert not chemin.exists()
    assert (tmp_path / "transcrit" / chemin.name).exists()


def test_bloc_sans_voix_est_quand_meme_envoye(tmp_path: Path) -> None:
    chemin = deposer_bloc(tmp_path, 0, 0.0, "2026-12-14T09:00:30.000Z")
    st = transcripteur(tmp_path, FauxMoteur()).traiter(chemin)
    assert st is not None
    assert (st.voix, st.segments, st.langue, st.proba_langue) == (False, [], None, None)
    assert (tmp_path / "a-envoyer" / f"edge-a__{VIDEO}__0__st.json").exists()


def test_bloc_deja_envoye_n_est_pas_retranscrit(tmp_path: Path) -> None:
    """Arrêt entre le dépôt du descripteur st et le rangement du bloc audio."""
    chemin = deposer_bloc(tmp_path, 4, 120.0, "2026-12-14T09:02:00.000Z")
    (tmp_path / "envoye").mkdir()
    (tmp_path / "envoye" / f"edge-a__{VIDEO}__4__st.json").write_text("{}")
    moteur = FauxMoteur()
    assert transcripteur(tmp_path, moteur).traiter(chemin) is None
    assert moteur.appels == []
    assert (tmp_path / "transcrit" / chemin.name).exists()


def test_ordre_de_production(tmp_path: Path) -> None:
    deposer_bloc(tmp_path, 7, 210.0, "2026-12-14T09:03:30.000Z")
    deposer_bloc(tmp_path, 1, 30.0, "2026-12-14T09:00:30.000Z")
    deposer_bloc(tmp_path, 3, 90.0, "2026-12-14T09:01:30.000Z")
    noms = [json.loads(p.read_text())["numero"] for p in transcripteur(
        tmp_path, FauxMoteur()).a_traiter()]
    assert noms == [1, 3, 7]


def test_boucle_ignore_un_descripteur_illisible_et_s_arrete(tmp_path: Path) -> None:
    t = transcripteur(tmp_path, FauxMoteur())
    (tmp_path / "a-transcrire" / "abime.json").write_text("{pas du json")
    deposer_bloc(tmp_path, 0, 0.0, "2026-12-14T09:00:30.000Z")
    arret = threading.Event()
    fil = threading.Thread(target=t.executer, args=(arret,))
    fil.start()
    limite = time.monotonic() + 10
    while not (tmp_path / "a-envoyer" / f"edge-a__{VIDEO}__0__st.json").exists():
        assert time.monotonic() < limite, "bloc non traité"
        time.sleep(0.05)
    arret.set()
    fil.join(timeout=5)
    assert not fil.is_alive()
    assert (tmp_path / "a-transcrire" / "abime.json").exists()


def test_le_decoupeur_ne_republie_pas_un_bloc_transcrit(tmp_path: Path) -> None:
    chemin = deposer_bloc(tmp_path, 5, 150.0, "2026-12-14T09:02:30.000Z")
    transcripteur(tmp_path, FauxMoteur()).traiter(chemin)
    decoupeur = Decoupeur(ConfigDecoupeur(node="edge-a", flux="cam1", titre="Caméra 1",
                                          source="mire", racine=tmp_path))
    assert decoupeur._deja_publie(chemin.name)


def test_moteur_whisper_bloc_silencieux_sans_charger_le_modele(tmp_path: Path) -> None:
    pytest.importorskip("faster_whisper")
    from edge.transcripteur import MoteurWhisper

    wav = tmp_path / "blk_000000.wav"
    ecrire_wav(wav, 30.0)
    moteur = MoteurWhisper("small", tmp_path / "modeles")
    resultat = moteur.transcrire(wav)
    assert resultat == Resultat(voix=False)
    assert resultat.diagnostic == {"parole_s": 0.0}
    assert moteur._whisper is None


def test_diagnostic_du_moteur_dans_le_journal(tmp_path: Path,
                                              caplog: pytest.LogCaptureFixture) -> None:
    """Un bloc sans réplique dit pourquoi : parole détectée, langue, fenêtres écartées."""
    diagnostic = {"parole_s": 30.0, "langue_detectee": "fr", "fenetres_ecartees": 1}
    moteur = FauxMoteur({"blk_000006.wav": Resultat(voix=False, diagnostic=diagnostic)})
    chemin = deposer_bloc(tmp_path, 6, 180.0, "2026-12-14T09:03:00.000Z")
    with caplog.at_level("INFO", logger="edge.transcripteur"):
        transcripteur(tmp_path, moteur).traiter(chemin)
    (record,) = [r for r in caplog.records if r.getMessage() == "bloc transcrit"]
    assert (record.voix, record.parole_s, record.langue_detectee, record.fenetres_ecartees) \
        == (False, 30.0, "fr", 1)


def test_releves_whisper_comptent_les_decisions_sans_les_propager(
        caplog: pytest.LogCaptureFixture) -> None:
    """Messages de débogage de faster-whisper 1.2 (transcribe.py), comptés puis non relayés."""
    import logging

    from edge.transcripteur import _RelevesWhisper

    journal = logging.getLogger("faster_whisper")
    niveau = journal.level
    with caplog.at_level("DEBUG"), _RelevesWhisper() as releves:
        journal.debug("Compression ratio threshold is not met with temperature %.1f (%f > %f)",
                      0.0, 2.7, 2.4)
        journal.debug("Log probability threshold is not met with temperature %.1f (%f < %f)",
                      0.0, -1.2, -1.0)
        journal.debug("Log probability threshold is not met with temperature %.1f (%f < %f)",
                      0.2, -1.1, -1.0)
        journal.debug("No speech threshold is met (%f > %f)", 0.8, 0.6)
    assert releves.compte == {"rejets_compression": 1, "rejets_logprob": 2,
                              "fenetres_ecartees": 1}
    assert not [r for r in caplog.records if r.name == "faster_whisper"]
    assert (journal.level, journal.propagate) == (niveau, True)
    assert releves not in journal.handlers


def test_moteur_whisper_charge_le_modele_inclus(tmp_path: Path, monkeypatch) -> None:
    """Modèle dans <dossier>/<nom>/model.bin (image, D6) : chargé par son chemin, sans réseau."""
    faster_whisper = pytest.importorskip("faster_whisper")
    from edge.transcripteur import MoteurWhisper

    appels = []

    class FauxWhisperModel:
        def __init__(self, modele: str, **options) -> None:
            appels.append((modele, options["download_root"]))

    monkeypatch.setattr(faster_whisper, "WhisperModel", FauxWhisperModel)
    (tmp_path / "small").mkdir()
    (tmp_path / "small" / "model.bin").write_bytes(b"poids")
    moteur = MoteurWhisper("small", tmp_path)
    assert moteur.chemin_local() == tmp_path / "small"
    moteur._modele()
    assert appels == [(str(tmp_path / "small"), None)]
    # Sans modèle inclus (essai hors de l'image) : nom du modèle, téléchargé dans le dossier.
    autre = tmp_path / "vide"
    moteur = MoteurWhisper("small", autre)
    assert moteur.chemin_local() is None
    moteur._modele()
    assert appels[-1] == ("small", str(autre))

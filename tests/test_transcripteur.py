"""Transcripteur de l'Edge (B3, S1-3), testé seul avec des descripteurs audio déposés à la main.

Le vrai modèle n'est pas chargé ici : un faux moteur rend des résultats connus. Seule la
détection de voix de MoteurWhisper est testée en vrai, sur un bloc silencieux (le VAD est
livré avec faster-whisper, sans téléchargement).
"""

from __future__ import annotations

import json
import os
import threading
import time
import wave
from pathlib import Path

import pytest

from common.contrat import Descripteur, SousTitres
from common.fichiers import ecrire_json, sha256
from common.ids import EventId
from edge.decoupeur import ConfigDecoupeur, Decoupeur
from edge.politique import ConfigPolitique, Politique
from edge.transcripteur import ConfigTranscripteur, Resultat, Transcripteur

VIDEO = "cam1-20261214-090000"


class FauxMoteur:
    nom = "faux"

    def __init__(self, resultats: dict[str, Resultat] | None = None) -> None:
        self.resultats = resultats or {}
        self.appels: list[str] = []

    def transcrire(self, wav: Path, abandonner=None) -> Resultat:
        self.appels.append(wav.name)
        return self.resultats.get(wav.name, Resultat(voix=False))


class MoteurLent:
    """Calcul simulé : `secondes` d'attente, interrompu si `abandonner` devient vrai."""

    nom = "lent"

    def __init__(self, secondes: float) -> None:
        self.secondes = secondes

    def transcrire(self, wav: Path, abandonner=None) -> Resultat:
        fin = time.monotonic() + self.secondes
        while time.monotonic() < fin:
            if abandonner is not None and abandonner():
                return Resultat(voix=True, abandonne=True)
            time.sleep(0.02)
        return Resultat(voix=True, langue="fr", proba_langue=0.9,
                        segments=[(0.0, 1.0, "Bonjour.", -0.2)])


class MoteurEnEchec(MoteurLent):
    def transcrire(self, wav: Path, abandonner=None) -> Resultat:
        raise ValueError("WAV illisible")


def moteur_de_processus(secondes: float, echec: bool = False) -> MoteurLent:
    """Fabrique passée à MoteurIsole : appelée dans le processus de calcul."""
    return (MoteurEnEchec if echec else MoteurLent)(secondes)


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


def lien(racine: Path, age_s: float | None) -> None:
    """Dernière confirmation du Cloud il y a `age_s` secondes (None : jamais)."""
    envoye = racine / "envoye"
    envoye.mkdir(parents=True, exist_ok=True)
    if age_s is not None:
        instant = time.time() - age_s
        os.utime(envoye, (instant, instant))
    else:
        os.utime(envoye, (0, 0))


def maintenant_utc() -> str:
    from common.timeutil import utc_now

    return utc_now()


def test_lien_disponible_selon_la_derniere_confirmation(tmp_path: Path) -> None:
    t = transcripteur(tmp_path, FauxMoteur())
    lien(tmp_path, 5)
    assert t.lien_disponible()
    lien(tmp_path, 120)
    assert not t.lien_disponible()


def test_budget_depasse_avec_lien_brouillon_abandonne(tmp_path: Path,
                                                    caplog: pytest.LogCaptureFixture) -> None:
    """D7 : lien disponible, calcul au-delà du budget → voix vraie, aucun segment."""
    chemin = deposer_bloc(tmp_path, 7, 210.0, maintenant_utc())
    t = Transcripteur(ConfigTranscripteur(racine=tmp_path, budget_s=0.2), MoteurLent(30))
    lien(tmp_path, 1)
    debut = time.monotonic()
    with caplog.at_level("INFO", logger="edge.transcripteur"):
        st = t.traiter(chemin)
    assert time.monotonic() - debut < 5
    assert st is not None
    assert (st.voix, st.segments, st.langue, st.version) == (True, [], None, "brouillon")
    (record,) = [r for r in caplog.records if r.getMessage() == "brouillon abandonné"]
    assert record.abandon == "budget"
    assert (tmp_path / "a-envoyer" / f"edge-a__{VIDEO}__7__st.json").exists()


def test_budget_depasse_sans_lien_bloc_termine(tmp_path: Path) -> None:
    """D7 : lien coupé, le brouillon est le seul sous-titre ; il est terminé."""
    chemin = deposer_bloc(tmp_path, 8, 240.0, maintenant_utc())
    t = Transcripteur(ConfigTranscripteur(racine=tmp_path, budget_s=0.1), MoteurLent(0.6))
    lien(tmp_path, None)
    st = t.traiter(chemin)
    assert st is not None and st.voix and [s.texte for s in st.segments] == ["Bonjour."]
    assert st.calcul_s >= 0.5


def test_garde_fou_de_retard_saute_whisper(tmp_path: Path, monkeypatch) -> None:
    """Bloc en attente depuis plus que retard_max_s : pas de Whisper, VAD seulement."""
    import edge.transcripteur as module

    moteur = FauxMoteur()
    cfg = ConfigTranscripteur(racine=tmp_path, retard_max_s=60.0)
    silence = deposer_bloc(tmp_path, 9, 270.0, "2026-12-14T09:04:30.000Z")
    st = Transcripteur(cfg, moteur).traiter(silence)
    assert st is not None and (st.voix, st.segments) == (False, [])
    monkeypatch.setattr(module, "parole_s", lambda audio: 12.5)
    parole = deposer_bloc(tmp_path, 10, 300.0, "2026-12-14T09:05:00.000Z")
    st = Transcripteur(cfg, moteur).traiter(parole)
    assert st is not None and (st.voix, st.segments) == (True, [])
    assert moteur.appels == []
    recent = deposer_bloc(tmp_path, 11, 330.0, maintenant_utc())
    Transcripteur(cfg, moteur).traiter(recent)
    assert moteur.appels == ["blk_000011.wav"]


def test_moteur_isole_rend_le_resultat_du_processus(tmp_path: Path) -> None:
    from functools import partial

    from edge.transcripteur import MoteurIsole

    moteur = MoteurIsole("lent", partial(moteur_de_processus, 0.1))
    try:
        resultat = moteur.transcrire(tmp_path / "blk_000000.wav")
        assert resultat.segments == [(0.0, 1.0, "Bonjour.", -0.2)]
        assert moteur.transcrire(tmp_path / "blk_000001.wav").voix  # même processus
    finally:
        moteur.arreter()


def test_moteur_isole_arrete_le_calcul_puis_repart(tmp_path: Path) -> None:
    from functools import partial

    from edge.transcripteur import MoteurIsole

    moteur = MoteurIsole("lent", partial(moteur_de_processus, 60))
    try:
        debut = time.monotonic()
        demande = debut + 0.5
        resultat = moteur.transcrire(tmp_path / "blk_000000.wav",
                                     lambda: time.monotonic() > demande)
        assert resultat == Resultat(voix=True, abandonne=True)
        assert time.monotonic() - debut < 10
        assert moteur._processus is None  # processus arrêté : le CPU est rendu
        moteur._fabrique = partial(moteur_de_processus, 0.1)
        assert moteur.transcrire(tmp_path / "blk_000001.wav").segments  # relancé
    finally:
        moteur.arreter()


def test_moteur_isole_rend_l_erreur_du_bloc(tmp_path: Path) -> None:
    from functools import partial

    from edge.transcripteur import MoteurIsole

    moteur = MoteurIsole("lent", partial(moteur_de_processus, 0.1, echec=True))
    try:
        with pytest.raises(ValueError, match="WAV illisible"):
            moteur.transcrire(tmp_path / "blk_000000.wav")
    finally:
        moteur.arreter()


def politique_ecrite(racine: Path, decision: str, applique: bool = True) -> None:
    """politique.json tel que l'écrit la politique (S3-2) pour le flux cam1."""
    ecrire_json(racine / "politique.json", {"flux": {"cam1": {
        "decision": decision, "applique": applique}}, "maj": "2026-12-22T10:00:00.000Z"})


def test_flux_deporte_saute_whisper(tmp_path: Path, monkeypatch) -> None:
    """Déport (#132) : pas de Whisper ; la VAD dit si le bloc part au Cloud."""
    import edge.transcripteur as module

    moteur = FauxMoteur()
    politique_ecrite(tmp_path, "deport")
    st = transcripteur(tmp_path, moteur).traiter(deposer_bloc(tmp_path, 0, 0.0, maintenant_utc()))
    assert st is not None and (st.voix, st.segments) == (False, [])
    monkeypatch.setattr(module, "parole_s", lambda audio: 8.0)
    st = transcripteur(tmp_path, moteur).traiter(deposer_bloc(tmp_path, 1, 30.0, maintenant_utc()))
    assert st is not None and (st.voix, st.segments, st.version) == (True, [], "brouillon")
    assert moteur.appels == []


@pytest.mark.parametrize("decision, applique", [("edge", True), ("degrade", True),
                                                ("deport", False)])
def test_whisper_tourne_hors_deport_applique(tmp_path: Path, decision: str,
                                             applique: bool) -> None:
    moteur = FauxMoteur()
    politique_ecrite(tmp_path, decision, applique)
    transcripteur(tmp_path, moteur).traiter(deposer_bloc(tmp_path, 0, 0.0, maintenant_utc()))
    assert moteur.appels == ["blk_000000.wav"]


def test_deport_vide_le_retard_puis_le_flux_revient_sur_l_edge(
        tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """Critère de #132 : un flux déporté n'occupe plus Whisper, son retard tombe, et la
    politique le rend à l'Edge une fois la durée minimale passée (hystérésis de D5)."""
    import logging

    moteur = FauxMoteur()
    t = transcripteur(tmp_path, moteur)
    p = Politique(tmp_path, ConfigPolitique(duree_min_s=60, periode_s=0, deport_possible=True),
                  maintenant=0)
    vieux = time.time() - 150  # trois blocs en retard : Edge débordé
    for n in range(3):
        deposer_bloc(tmp_path, n, 30.0 * n, _utc(vieux + 30 * n))
    assert p.tour(0, 1000, 0, False, maintenant=61, maintenant_utc=time.time())["cam1"] == "deport"
    with caplog.at_level(logging.WARNING, logger="edge.transcripteur"):
        for chemin in t.a_traiter():
            t.traiter(chemin)
    assert moteur.appels == []
    assert {r.abandon for r in caplog.records if r.message == "brouillon abandonné"} <= {"deport"}
    assert not list((tmp_path / "a-transcrire").iterdir())
    # Plus de retard, mais la décision tient 60 s ; ensuite, retour à l'Edge et à Whisper.
    assert p.tour(0, 1000, 0, False, maintenant=100, maintenant_utc=time.time())["cam1"] == "deport"
    assert p.tour(0, 1000, 0, False, maintenant=122, maintenant_utc=time.time())["cam1"] == "edge"
    t.traiter(deposer_bloc(tmp_path, 3, 90.0, maintenant_utc()))
    assert moteur.appels == ["blk_000003.wav"]


def _utc(instant: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(instant, UTC).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z")

"""Métriques applicatives de l'Edge (S4-1 a, #129) : point /metrics et compteurs des blocs."""

from __future__ import annotations

import subprocess
import sys
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from common.contrat import Descripteur, Reprise, VideoMeta
from common.fichiers import ecrire_json, sha256
from common.ids import EventId
from common.timeutil import utc_now
from edge import metriques
from edge.app import create_app
from edge.decoupeur import ConfigDecoupeur, Decoupeur
from edge.settings import EdgeSettings
from edge.transcripteur import ConfigTranscripteur, Resultat, Transcripteur

VIDEO = "cam1-20261222-090000"


def valeur(nom: str, **libelles: str) -> float:
    return REGISTRY.get_sample_value(nom, libelles) or 0.0


class Moteur:
    nom = "faux"

    def __init__(self, resultat: Resultat) -> None:
        self.resultat = resultat

    def transcrire(self, wav: Path, abandonner=None) -> Resultat:
        return self.resultat


def deposer_bloc(racine: Path, numero: int, produit: str) -> Path:
    wav = racine / "videos" / VIDEO / "audio" / f"blk_{numero:06d}.wav"
    wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(b"\x00\x00" * 16000)
    d = Descripteur(
        type="audio", cle=EventId("edge-a", VIDEO, numero, "audio").key(), node="edge-a",
        video=VIDEO, numero=numero, variante="audio", reprise=0,
        fichier=wav.relative_to(racine).as_posix(), octets=wav.stat().st_size,
        sha256=sha256(wav), debut_s=30.0 * numero, duree_s=30.0, produit=produit,
    )
    chemin = racine / "a-transcrire" / d.nom_fichier()
    ecrire_json(chemin, d)
    return chemin


def test_point_metrics_au_format_prometheus(tmp_path: Path) -> None:
    client = TestClient(create_app(EdgeSettings(node_id="edge-a", buffer_dir=tmp_path)))
    reponse = client.get("/metrics")
    assert reponse.status_code == 200
    assert reponse.headers["content-type"].startswith("text/plain")
    for nom in ("vidp_edge_blocs_transcrits_total", "vidp_edge_calcul_bloc_secondes_bucket",
                "vidp_edge_retard_publication_secondes", "vidp_edge_imports_decoupes_total"):
        assert nom in reponse.text


def test_transcripteur_compte_texte_sans_voix_et_abandon(tmp_path: Path, monkeypatch) -> None:
    import edge.transcripteur as module

    avant = {r: valeur("vidp_edge_blocs_transcrits_total", resultat=r)
             for r in ("texte", "sans_voix", "abandonne")}
    retard = valeur("vidp_edge_brouillons_abandonnes_total", cause="retard")
    calculs = valeur("vidp_edge_calcul_bloc_secondes_count")
    texte = Resultat(voix=True, langue="fr", proba_langue=0.9,
                     segments=[(0.0, 1.0, "Bonjour.", -0.2)])
    cfg = ConfigTranscripteur(racine=tmp_path, retard_max_s=600.0)
    Transcripteur(cfg, Moteur(texte)).traiter(deposer_bloc(tmp_path, 0, utc_now()))
    Transcripteur(cfg, Moteur(Resultat(voix=False))).traiter(
        deposer_bloc(tmp_path, 1, utc_now()))
    monkeypatch.setattr(module, "parole_s", lambda audio: 8.0)  # garde-fou : bloc trop ancien
    Transcripteur(cfg, Moteur(texte)).traiter(
        deposer_bloc(tmp_path, 2, "2026-12-01T09:00:00.000Z"))
    apres = {r: valeur("vidp_edge_blocs_transcrits_total", resultat=r)
             for r in ("texte", "sans_voix", "abandonne")}
    assert {r: apres[r] - avant[r] for r in apres} == {"texte": 1, "sans_voix": 1, "abandonne": 1}
    assert valeur("vidp_edge_brouillons_abandonnes_total", cause="retard") - retard == 1
    assert valeur("vidp_edge_calcul_bloc_secondes_count") - calculs == 3


def decoupeur(racine: Path, mode: str) -> Decoupeur:
    d = Decoupeur(ConfigDecoupeur(node="edge-a", flux="cam1", titre="Caméra 1",
                                  source="mire", racine=racine))
    d.video = VideoMeta(node="edge-a", video=VIDEO, titre="Caméra 1", mode=mode,
                        debut="2026-12-22T09:00:00.000Z", audio=True)
    return d


@pytest.mark.parametrize("mode", ["direct", "import"])
def test_retard_de_publication_du_direct_seulement(tmp_path: Path, mode: str) -> None:
    d = decoupeur(tmp_path, mode)
    segment = d.dossier / "480p" / "seg_000000.ts"
    segment.parent.mkdir(parents=True)
    segment.write_bytes(b"ts")
    publies = valeur("vidp_edge_elements_publies_total", type="segment", variante="480p",
                     mode=mode)
    retards = valeur("vidp_edge_retard_publication_secondes_count", variante="480p")
    reprise = Reprise(reprise=0, lancee="2026-12-22T09:00:00.000Z", premier_segment=0,
                      premier_bloc=0, premier_original=0, decalage_s=0.0)
    assert d._publier_element("segment", "480p", segment, reprise, 0.0, 6.0, "a-envoyer")[1]
    assert valeur("vidp_edge_elements_publies_total", type="segment", variante="480p",
                  mode=mode) - publies == 1
    attendu = 1 if mode == "direct" else 0
    assert valeur("vidp_edge_retard_publication_secondes_count", variante="480p") - retards \
        == attendu


def test_instant_horodatage_du_contrat() -> None:
    assert metriques.instant("1970-01-01T00:01:00.500Z") == 60.5


def test_metriques_declarees_au_demarrage_de_l_application(tmp_path: Path) -> None:
    """Processus neuf, sans les blocs : /metrics porte déjà les métriques de l'Edge."""
    script = (
        "import sys; from pathlib import Path; from fastapi.testclient import TestClient;"
        "from edge.app import create_app; from edge.settings import EdgeSettings;"
        "c = TestClient(create_app(EdgeSettings(node_id='edge-a', buffer_dir=Path(sys.argv[1]))));"
        "print(c.get('/metrics').text)"
    )
    sortie = subprocess.run([sys.executable, "-c", script, str(tmp_path)],  # noqa: S603
                            capture_output=True, text=True, check=True).stdout
    assert "vidp_edge_calcul_bloc_secondes_count 0.0" in sortie

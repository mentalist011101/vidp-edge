"""Tests de la politique adaptative de l'Edge (S3-2, D5)."""

from __future__ import annotations

import json
import logging
import math
import random
import threading
import time
from pathlib import Path

import pytest

from edge.envoyeur import ConfigEnvoyeur, Envoyeur
from edge.politique import (
    ACTIONS,
    DEPORT_NON_APPLIQUE,
    POLITIQUE,
    Autonomie,
    ConfigPolitique,
    Politique,
    flux_de,
    flux_deporte,
    lire_politique,
)
from tests.outils_envoi import FauxCloud, deposer_tout, faux_cloud

VIDEO = "cam1-20261222-090000"
T0 = 1_766_394_000.0  # instant UTC de référence des tests (secondes)


def horodatage(instant: float) -> str:
    from datetime import UTC, datetime

    return datetime.fromtimestamp(instant, UTC).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z")


def attente_whisper(racine: Path, video: str, numero: int, produit: float) -> None:
    """Un bloc audio qui attend le transcripteur (seuls `video` et `produit` sont lus)."""
    dossier = racine / "a-transcrire"
    dossier.mkdir(parents=True, exist_ok=True)
    (dossier / f"edge-a__{video}__{numero}__-.json").write_text(json.dumps(
        {"type": "audio", "video": video, "numero": numero, "produit": horodatage(produit)}))


def sous_titres(racine: Path, video: str, bloc: int, logprobs: list[float]) -> None:
    dossier = racine / "videos" / video / "st"
    dossier.mkdir(parents=True, exist_ok=True)
    segments = [{"debut_s": i, "fin_s": i + 1, "texte": "x", "logprob": lp}
                for i, lp in enumerate(logprobs)]
    (dossier / f"blk_{bloc:06d}.json").write_text(json.dumps({"bloc": bloc,
                                                              "segments": segments}))


RAPIDE = ConfigPolitique(duree_min_s=60, periode_s=0, fenetre_s=60, pente_min_s=10)


# Signaux


def test_flux_de_la_video() -> None:
    assert flux_de("cam1-20261222-091100") == "cam1"
    assert flux_de("salle-b-20261222-091100") == "salle-b"
    assert flux_de("import-abc123") == "import-abc123"


def test_autonomie_pente_et_temps_avant_le_plafond() -> None:
    a = Autonomie(fenetre_s=60, pente_min_s=10)
    a.ajouter(0, 0)
    assert a.secondes(0, 1000) is None  # un seul point
    a.ajouter(5, 500)
    assert a.secondes(500, 1000) is None  # moins de 10 s observées
    for t in range(10, 61, 5):
        a.ajouter(t, 100 * t)  # +100 octets/s
    assert a.pente() == pytest.approx(100)
    assert a.secondes(6000, 10_000) == pytest.approx(40)
    assert a.secondes(10_000, 10_000) == 0.0
    a.ajouter(120, 0)  # la fenêtre ne garde que les 60 dernières secondes
    assert a.pente() < 0 and math.isinf(a.secondes(0, 10_000))


def test_retard_par_flux_et_descripteur_illisible(tmp_path: Path) -> None:
    attente_whisper(tmp_path, VIDEO, 3, T0 - 40)
    attente_whisper(tmp_path, VIDEO, 4, T0 - 10)
    attente_whisper(tmp_path, "cam2-20261222-090000", 1, T0 - 5)
    (tmp_path / "a-transcrire" / "abime.json").write_text("{")
    retards = Politique(tmp_path, RAPIDE).retards(T0)
    assert retards == {"cam1": pytest.approx(40), "cam2": pytest.approx(5)}


def test_confiance_des_derniers_blocs_de_la_video_en_cours(tmp_path: Path) -> None:
    sous_titres(tmp_path, "cam1-20261222-080000", 0, [-3.0])  # vidéo précédente : ignorée
    sous_titres(tmp_path, VIDEO, 0, [-0.1])  # hors des 4 derniers blocs
    sous_titres(tmp_path, VIDEO, 1, [-0.2, -0.4])
    sous_titres(tmp_path, VIDEO, 2, [])  # sans voix
    sous_titres(tmp_path, VIDEO, 3, [-1.5, -1.1])  # douteux
    sous_titres(tmp_path, VIDEO, 4, [-0.3])
    c = Politique(tmp_path, RAPIDE).confiances()
    assert c == {"cam1": {"logprob_moyen": pytest.approx(-0.7), "blocs_douteux": [3]}}


def test_seuils_incoherents_refuses() -> None:
    with pytest.raises(ValueError):
        ConfigPolitique(retard_bas_s=90, retard_haut_s=45)
    with pytest.raises(ValueError):
        ConfigPolitique(autonomie_basse_s=600, autonomie_haute_s=300)


# Décisions


@pytest.mark.parametrize(("deborde", "lien_bon", "decision"), [
    (False, True, "edge"), (False, False, "edge"),
    (True, True, "deport"), (True, False, "degrade"),
])
def test_grille_de_d5(deborde: bool, lien_bon: bool, decision: str) -> None:
    assert Politique.cible(deborde, lien_bon) == decision


@pytest.mark.parametrize("possible", [True, False])
def test_deport_applique_seulement_avec_l_audio_opus(tmp_path: Path, possible: bool) -> None:
    """#132 : sans audio Opus au Cloud, `deport` est publié mais sans effet."""
    attente_whisper(tmp_path, VIDEO, 0, T0 - 120)
    attente_whisper(tmp_path, "cam2-20261222-090000", 0, T0 - 10)
    p = Politique(tmp_path, ConfigPolitique(duree_min_s=0, periode_s=0,
                                            deport_possible=possible), maintenant=0)
    assert p.tour(0, 1000, 0, False, maintenant=1, maintenant_utc=T0) == {
        "cam1": "deport", "cam2": "edge"}
    cam1 = lire_politique(tmp_path)["flux"]["cam1"]
    assert cam1["applique"] is possible
    assert cam1["action"] == (ACTIONS["deport"] if possible else DEPORT_NON_APPLIQUE)
    # Le transcripteur ne saute Whisper que pour un déport appliqué, et seulement pour ce flux.
    assert flux_deporte(tmp_path, VIDEO) is possible
    assert flux_deporte(tmp_path, "cam1-20261222-100000") is possible  # même flux, autre vidéo
    assert flux_deporte(tmp_path, "cam2-20261222-090000") is False
    assert flux_deporte(tmp_path / "absent", VIDEO) is False


def test_decision_et_changements_en_metriques(tmp_path: Path) -> None:
    """S4-1 b (#143) : décision courante par flux (1 ou 0) et changements comptés."""
    from prometheus_client import REGISTRY

    def v(nom: str, flux: str, decision: str) -> float:
        return REGISTRY.get_sample_value(nom, {"flux": flux, "decision": decision}) or 0.0

    video = "cam7-20261222-090000"  # flux propre au test : le registre est partagé
    changements = v("vidp_edge_changements_decision_total", "cam7", "deport")
    attente_whisper(tmp_path, video, 0, T0 - 120)
    p = Politique(tmp_path, ConfigPolitique(duree_min_s=0, periode_s=0), maintenant=0)
    p.tour(0, 1000, 0, False, maintenant=1, maintenant_utc=T0)
    assert [v("vidp_edge_decision", "cam7", d) for d in ("edge", "deport", "degrade")] == \
        [0, 1, 0]
    assert v("vidp_edge_changements_decision_total", "cam7", "deport") - changements == 1
    p.tour(0, 1000, 0, False, maintenant=2, maintenant_utc=T0)  # même décision : pas compté
    assert v("vidp_edge_changements_decision_total", "cam7", "deport") - changements == 1


def test_hysteresis_et_duree_minimale(tmp_path: Path) -> None:
    p = Politique(tmp_path, RAPIDE, maintenant=0)

    def avec_retard(t: float, retard: float) -> str:
        for f in (tmp_path / "a-transcrire").glob("*.json"):
            f.unlink()
        if retard > 0:
            attente_whisper(tmp_path, VIDEO, 0, T0 + t - retard)
        return p.tour(0, 1000, 0, False, maintenant=t, maintenant_utc=T0 + t)["cam1"]

    # Entre les deux seuils : l'Edge reste « à l'aise ».
    assert [avec_retard(t, r) for t, r in [(1, 50), (2, 85), (3, 60)]] == ["edge"] * 3
    # Seuil haut franchi, mais la décision de départ doit tenir 60 s.
    assert avec_retard(30, 95) == "edge"
    assert avec_retard(61, 95) == "deport"
    # Retard qui redescend entre les deux seuils : on reste débordé.
    assert avec_retard(100, 60) == "deport"
    # Sous le seuil bas, mais moins de 60 s après le changement… puis après.
    assert avec_retard(110, 30) == "deport"
    assert avec_retard(122, 30) == "edge"
    assert p.flux["cam1"].changements == 2


def test_lien_mauvais_degrade_au_lieu_de_deporter(tmp_path: Path) -> None:
    attente_whisper(tmp_path, VIDEO, 0, T0 - 200)
    cfg = ConfigPolitique(duree_min_s=0, periode_s=0, fenetre_s=60, pente_min_s=10)
    p = Politique(tmp_path, cfg, maintenant=0)
    assert p.tour(0, 1000, 0, True, maintenant=1, maintenant_utc=T0)["cam1"] == "degrade"
    # Lien revenu : il reste jugé mauvais tant que 10 s n'ont pas été observées.
    assert p.tour(0, 1000, 0, False, maintenant=5, maintenant_utc=T0)["cam1"] == "degrade"
    assert p.tour(0, 1000, 0, False, maintenant=11, maintenant_utc=T0)["cam1"] == "deport"
    # Un palier de dégradation actif suffit à juger le lien mauvais.
    assert p.tour(0, 1000, 1, False, maintenant=12, maintenant_utc=T0)["cam1"] == "degrade"
    # La file monte vite : plafond dans moins de 300 s.
    p = Politique(tmp_path, cfg, maintenant=0)
    for t in range(0, 31, 5):
        d = p.tour(t * 10, 2000, 0, False, maintenant=t, maintenant_utc=T0)["cam1"]
    assert d == "degrade" and p.lien_bon is False


def test_decisions_stables_sous_variation_du_debit(tmp_path: Path) -> None:
    """Critère de fin de S3-2 : l'Edge reste débordé pendant 40 min ; le débit du lien varie
    fort et vite (il alterne toutes les 10 s entre ±1 Mo/s autour de sa tendance, plus du
    bruit). Les décisions ne suivent que la tendance durable, jamais à moins de 60 s
    d'intervalle : lien qui suit la production → déport ; lien plus lent que la production →
    dégradé ; lien rétabli → de nouveau déport."""
    attente_whisper(tmp_path, VIDEO, 0, T0 - 3600)  # Edge débordé tout du long
    p = Politique(tmp_path, ConfigPolitique(periode_s=0), maintenant=0)
    plafond, octets, hasard = 200 * 10**6, 20 * 10**6, random.Random(21)  # noqa: S311
    decisions: list[tuple[int, str]] = []

    def phase(debut: int, fin: int, tendance: int) -> None:
        nonlocal octets
        for t in range(debut, fin):
            oscillation = 1_000_000 if (t // 10) % 2 else -1_000_000
            octets = max(0, octets + tendance + oscillation + hasard.randint(-200_000, 200_000))
            d = p.tour(octets, plafond, 0, False, maintenant=t, maintenant_utc=T0)["cam1"]
            if not decisions or decisions[-1][1] != d:
                decisions.append((t, d))

    phase(0, 600, 0)  # en moyenne, le lien suit la production
    phase(600, 1200, 500_000)  # le lien envoie 500 ko/s de moins que ce qui est produit
    phase(1200, 2400, -500_000)  # lien rétabli : la file se vide
    assert [d for _, d in decisions] == ["edge", "deport", "degrade", "deport"]
    instants = [t for t, _ in decisions]
    assert all(b - a >= 60 for a, b in zip(instants, instants[1:], strict=False))
    assert 600 < instants[2] < 1000 and instants[3] > 1200
    assert p.flux["cam1"].changements == 3


def test_decision_visible_dans_le_journal_et_le_fichier(tmp_path: Path,
                                                         caplog: pytest.LogCaptureFixture) -> None:
    attente_whisper(tmp_path, VIDEO, 0, T0 - 120)
    sous_titres(tmp_path, VIDEO, 0, [-1.4])
    p = Politique(tmp_path, ConfigPolitique(duree_min_s=0, periode_s=0), maintenant=0)
    with caplog.at_level(logging.WARNING, logger="edge.politique"):
        p.tour(0, 1000, 0, False, maintenant=1, maintenant_utc=T0)
    [record] = [r for r in caplog.records if r.message == "décision de politique"]
    assert record.flux == "cam1" and record.decision == "deport" and record.avant == "edge"
    assert record.retard_s == 120.0 and record.action == DEPORT_NON_APPLIQUE
    etat = lire_politique(tmp_path)
    cam1 = etat["flux"]["cam1"]
    assert cam1["decision"] == "deport" and cam1["raison"] == "Edge débordé, lien bon"
    assert cam1["applique"] is False
    assert cam1["signaux"]["blocs_douteux"] == [0] and cam1["signaux"]["autonomie_s"] is None
    assert etat["maj"].endswith("Z")
    assert lire_politique(tmp_path / "absent") == {}


def test_periode_entre_deux_evaluations(tmp_path: Path) -> None:
    p = Politique(tmp_path, ConfigPolitique(periode_s=5), maintenant=0)
    p.tour(0, 1000, 0, False, maintenant=10, maintenant_utc=T0)
    attente_whisper(tmp_path, VIDEO, 0, T0 - 500)
    assert p.tour(0, 1000, 0, False, maintenant=12, maintenant_utc=T0) == {}
    assert not p.pret(12) and p.pret(15)


# Dans l'envoyeur


def suivre(racine: Path, attendu: str, limite_s: float = 20) -> dict:
    limite = time.monotonic() + limite_s
    while time.monotonic() < limite:
        etat = lire_politique(racine).get("flux", {}).get("cam1", {})
        if etat.get("decision") == attendu:
            return etat
        time.sleep(0.05)
    raise AssertionError(f"décision {attendu!r} jamais prise : {lire_politique(racine)}")


def lancer(racine: Path, url: str, cfg: ConfigPolitique) -> tuple[threading.Event,
                                                                  threading.Thread]:
    e = Envoyeur(ConfigEnvoyeur(racine=racine, cloud_url=url, scrutation_s=0.05, alea=0,
                                delai_connexion_s=0.2, politique=cfg))
    arret = threading.Event()
    fil = threading.Thread(target=e.executer, args=(arret,))
    fil.start()
    return arret, fil


def test_envoyeur_publie_les_decisions(tmp_path: Path) -> None:
    """L'envoyeur évalue la politique : Edge débordé et Cloud joignable → déport ; Cloud
    injoignable → dégradé ; transcripteur rattrapé → retour sur l'Edge."""
    cfg = ConfigPolitique(duree_min_s=0.2, periode_s=0.05, fenetre_s=2, pente_min_s=0.5)
    joignable, coupe = tmp_path / "joignable", tmp_path / "coupe"
    for racine in (joignable, coupe):
        deposer_tout(racine)
        attente_whisper(racine, VIDEO, 0, time.time() - 300)

    with faux_cloud(FauxCloud(panne_tous_les=0)) as (_etat, url):
        arret, fil = lancer(joignable, url, cfg)
        try:
            etat = suivre(joignable, "deport")
            assert etat["raison"] == "Edge débordé, lien bon"
        finally:
            arret.set()
            fil.join(timeout=30)

    arret, fil = lancer(coupe, "http://127.0.0.1:9", cfg)  # rien n'écoute sur ce port
    try:
        etat = suivre(coupe, "degrade")
        assert etat["signaux"]["lien_coupe"] is True
        for f in (coupe / "a-transcrire").glob("*.json"):
            f.unlink()
        etat = suivre(coupe, "edge")
        assert etat["raison"] == "Edge à l'aise" and etat["changements"] == 2
    finally:
        arret.set()
        fil.join(timeout=30)
    assert (coupe / POLITIQUE).is_file()

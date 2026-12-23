"""Déroulé d'un essai (experiments/essai/lancer.py), avec un pilote et une horloge simulés."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from edge.buffer import _SCHEMA
from experiments.analyseur.essai import lire
from experiments.essai import lancer as la
from experiments.essai import perturbations, plan
from experiments.essai.pilote import Resultat, instant_docker

T0 = 1_800_000_000.0


@dataclass
class HorlogeFausse:
    t: float = T0

    def maintenant(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.t += s


@dataclass
class PiloteFaux:
    """Le Cloud reçoit un segment 360p toutes les 6 s, 2 s après sa capture, sauf pendant la
    coupure de edge-a (tout arrive 3 s après le retrait)."""

    horloge: HorlogeFausse
    nom: str = "faux"
    edges: tuple[str, ...] = ("edge-a",)
    lancees: list[str] = field(default_factory=list)
    coupure: tuple[float, float] | None = None
    retrait_prevu: float | None = None
    attente_restante: int = 2
    applique_en_retard_s: float = 0.0
    dossier_tmp: str = ""  # dossier de test (tmp_path)
    ignorer_variables: bool = False

    def remise_a_zero(self, variables: dict[str, str]) -> None:
        self.lancees.append(f"remise {variables}")
        self.variables = {} if self.ignorer_variables else variables
        self.horloge.dormir(30)
        self.cameras = self.horloge.t

    def demarrage_cameras(self) -> dict[str, float]:
        return dict.fromkeys(self.edges, self.cameras)

    @contextmanager
    def observation(self):
        yield "http://observation:9090", None

    def arreter_cameras(self) -> None:
        self.lancees.append(f"arret {self.horloge.t}")

    def commandes(self, code: str, edge: str, duree_s: float) -> perturbations.Commandes:
        return perturbations.commandes(code, "ens3", None, duree_s)

    def sur_edge(self, edge: str, commande: str) -> Resultat:
        if "nft -f" in commande:
            self.horloge.dormir(self.applique_en_retard_s)
            self.coupure = (self.horloge.t, self.retrait_prevu)
        self.lancees.append(commande)
        actif = self.coupure and self.horloge.t < self.coupure[1]
        return Resultat(0, b"table inet vidp_essai { reject }" if actif and "nft list" in commande
                        else b"")

    def planifier_sur_edge(self, edge: str, delai_s: float, commande: str) -> Resultat:
        self.retrait_prevu = self.horloge.t + delai_s
        self.lancees.append(f"planifie {delai_s} {commande}")
        return Resultat(0, b"")

    def sql_csv(self, requete: str) -> str:
        t0 = self.cameras + 1
        sortie = io.StringIO()
        if "FROM videos" in requete:
            w = csv.writer(sortie)
            w.writerow(["id", "node", "video", "debut"])
            w.writerow([1, "edge-a", "cam1", la.iso(t0)])
            return sortie.getvalue()
        if "FROM segments" in requete:
            w = csv.writer(sortie)
            w.writerow(["video_id", "variante", "numero", "debut_s", "duree_s", "recu", "sha256"])
            n = 0
            while t0 + (n + 1) * 6 <= self.horloge.t:
                capture = t0 + (n + 1) * 6
                recu = capture + 2
                if self.coupure and self.coupure[0] <= capture < self.coupure[1] + 6:
                    recu = max(recu, self.coupure[1] + 3)
                if recu <= self.horloge.t:
                    w.writerow([1, "360p", n, n * 6, 6, la.iso(recu), "s"])
                n += 1
            return sortie.getvalue()
        return "x\n"

    def en_attente(self) -> dict[str, int]:
        self.attente_restante -= 1
        return {"edge-a": max(self.attente_restante, 0), "edge-b": 0, "cloud": 0}

    def copie_buffer(self, edge: str) -> bytes:
        chemin = Path(self.dossier_tmp) / f"{edge}.sqlite3"
        chemin.unlink(missing_ok=True)
        conn = sqlite3.connect(chemin)
        conn.executescript(_SCHEMA)
        conn.close()
        return chemin.read_bytes()

    def politique(self, edge: str) -> bytes:
        return b"{}"

    def verifier_segments(self) -> str:
        return "node,video,variante,numero,decodable,duree_s\n"

    def configuration(self) -> dict:
        env = [f"{k}={v}" for k, v in self.variables.items()]
        return {"edge-a": env, "edge-b": env}

    def machines(self) -> dict:
        return {"edge-a": {"vcpu": 2}}

    def empreintes_videos(self) -> dict[str, str]:
        return {"cam1.mp4": "a" * 64, "cam2.mp4": "b" * 64}


VIDEOS = {"edge-a": {"video": "C1", "fichier": "cam1.mp4", "sha256": "a" * 64, "duree_s": 180.0},
          "edge-b": {"video": "C6", "fichier": "cam2.mp4", "sha256": "b" * 64, "duree_s": 170.0}}


@pytest.fixture(autouse=True)
def sans_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pas de Prometheus dans les tests : exports simulés (incertitude d'horloge 4 ms)."""
    def prometheus(url: str, debut: float, fin: float, dossier: Path) -> list[str]:
        (dossier / "metriques").mkdir(exist_ok=True)
        serie = {"data": {"result": [{"metric": {"node": n},
                                      "values": [[fin - 15, "0.004"]]} for n in la.EDGES]}}
        for nom in ("attente_octets", "incertitude_horloge"):
            (dossier / "metriques" / f"{nom}.json").write_text(json.dumps(serie))
        return []
    monkeypatch.setattr(la, "exporter_prometheus", prometheus)
    monkeypatch.setattr(la, "exporter_energie", lambda *a: None)


def essai_court(mode: str = "HY", pert: str = "P1") -> plan.Essai:
    return plan.Essai(mode, pert, 2, 3, phases_s={"chauffe": 60, "nominal": 120,
                                                   "recuperation": 300, "retour": 60,
                                                   "vidange": 120})


def test_essai_complet_coupure(tmp_path: Path) -> None:
    h = HorlogeFausse()
    pilote = PiloteFaux(h, dossier_tmp=str(tmp_path))
    dossier = la.lancer(essai_court(), pilote, tmp_path, echelle=0.5,
                        horloge=la.Horloge(h.maintenant, h.dormir), videos=VIDEOS)
    assert dossier.name.endswith("_HY-P1_b2") and not (dossier / "INVALIDE").exists()
    assert "remise {'EDGE_TRAITEMENT': 'edge', 'EDGE_AUDIO_OPUS': 'true'}" in pilote.lancees[0]
    # Retrait planifié sur l'Edge AVANT l'application, pour la durée raccourcie (120 × 0,5).
    i_plan = next(i for i, c in enumerate(pilote.lancees) if c.startswith("planifie 60.0 nft"))
    i_app = next(i for i, c in enumerate(pilote.lancees) if "nft -f" in c)
    assert i_plan < i_app
    ph = json.loads((dossier / "phases.json").read_text())
    e = lire(dossier)
    debut_p, fin_p = e.phases["perturbation"]
    assert debut_p == pytest.approx(e.phases["nominal"][1]) and fin_p - debut_p == pytest.approx(60)
    # Récupération : reprise 3 s après le retrait (plus un sondage), puis la fenêtre de 60 s.
    duree_recup = e.phases["recuperation"][1] - e.phases["recuperation"][0]
    assert 63 <= duree_recup <= 63 + la.SONDAGE_S
    assert e.phases["retour"][1] - e.phases["retour"][0] == pytest.approx(60)
    assert f"arret {e.phases['retour'][1]}" in pilote.lancees
    assert ph["commandes"][-1]["retire"] is True
    plan_lu = json.loads((dossier / "plan.json").read_text())
    assert plan_lu["cameras"] == {"edge-a": {"video": "C1", "duree_s": 180.0}}
    assert plan_lu["edges"] == ["edge-a"] and "repetition_deux_edges" not in plan_lu
    for f in ("version.json", "machines.json", "cloud/segments.csv", "cloud/decodage.csv",
              "edge-a/buffer.sqlite3", "edge-a/politique.json", "configuration/services.json"):
        assert (dossier / f).exists(), f
    # Un seul Edge mesuré (point 1, #207) : rien n'est demandé à edge-b.
    assert not (dossier / "edge-b").exists()
    # TERMINE en dernier (point 13) ; pas de session.json hors campagne.
    assert (dossier / "TERMINE").exists() and not (dossier / "session.json").exists()


def test_repetition_a_deux_edge_marquee_non_comptee(tmp_path: Path) -> None:
    h = HorlogeFausse()
    pilote = PiloteFaux(h, dossier_tmp=str(tmp_path), edges=("edge-a", "edge-b"))
    dossier = la.lancer(essai_court(), pilote, tmp_path,
                        horloge=la.Horloge(h.maintenant, h.dormir), videos=VIDEOS)
    plan_lu = json.loads((dossier / "plan.json").read_text())
    assert plan_lu["edges"] == ["edge-a", "edge-b"] and plan_lu["repetition_deux_edges"]
    assert la.REMARQUE_DEUX_EDGES in plan_lu["remarque"]
    assert (dossier / "edge-b" / "politique.json").exists()
    assert not (dossier / "INVALIDE").exists()
    # La perturbation ne porte que sur edge-a.
    assert all(c["machine"] == "edge-a"
               for c in json.loads((dossier / "phases.json").read_text())["commandes"])


def test_videos_des_seuls_edges_de_l_essai() -> None:
    assert la.videos_de_l_essai(VIDEOS, ("edge-a",)) == {"edge-a": VIDEOS["edge-a"]}
    assert la.videos_de_l_essai(VIDEOS, ("edge-a", "edge-b")) == VIDEOS


def test_commande_k3s_refuse_un_edge_sans_video(tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    from experiments.essai import __main__ as cli

    config = tmp_path / "k3s.json"
    config.write_text(json.dumps({"hotes": {"edge-a": "x", "edge-b": "y", "cloud": "z"},
                                  "cartes": {"edge-a": "ens3", "edge-b": "ens3"}}))
    monkeypatch.setattr(cli, "lire_videos", lambda: {"edge-a": VIDEOS["edge-a"]})
    with pytest.raises(SystemExit):
        cli.main(["--pilote", "k3s", "--config", str(config), "lancer", "--mode", "HY",
                  "--perturbation", "P1"])


def test_perturbation_en_retard_rend_l_essai_invalide(tmp_path: Path) -> None:
    h = HorlogeFausse()
    pilote = PiloteFaux(h, applique_en_retard_s=3.0, dossier_tmp=str(tmp_path))
    dossier = la.lancer(essai_court(), pilote, tmp_path, horloge=la.Horloge(h.maintenant,
                                                                            h.dormir),
                        videos=VIDEOS)
    assert "perturbation appliquée à +3.0 s" in (dossier / "INVALIDE").read_text()
    # Invalide mais complet : TERMINE aussi (seul un essai coupé n'a ni l'un ni l'autre).
    assert (dossier / "TERMINE").exists()


def test_session_json_ecrit_au_debut(tmp_path: Path) -> None:
    h = HorlogeFausse()
    session = {"identifiant": "s20270115T0800Z", "membre": "membre-1", "rang": 3}
    dossier = la.lancer(essai_court(), PiloteFaux(h, dossier_tmp=str(tmp_path)), tmp_path,
                        horloge=la.Horloge(h.maintenant, h.dormir), videos=VIDEOS,
                        session=session)
    assert json.loads((dossier / "session.json").read_text()) == session


def test_video_differente_rend_l_essai_invalide(tmp_path: Path) -> None:
    h = HorlogeFausse()
    autres = {k: v | {"sha256": "c" * 64} for k, v in VIDEOS.items()}
    dossier = la.lancer(essai_court("CO", "P2"), PiloteFaux(h, dossier_tmp=str(tmp_path)), tmp_path,
                        horloge=la.Horloge(h.maintenant, h.dormir), videos=autres)
    assert "vidéo de edge-a" in (dossier / "INVALIDE").read_text()


def test_variables_du_mode_non_appliquees(tmp_path: Path) -> None:
    h = HorlogeFausse()
    pilote = PiloteFaux(h, dossier_tmp=str(tmp_path), ignorer_variables=True)
    with pytest.raises(RuntimeError, match="EDGE_TRAITEMENT"):
        la.lancer(essai_court("CO", "P1"), pilote, tmp_path,
                  horloge=la.Horloge(h.maintenant, h.dormir), videos=VIDEOS)
    # Arrêté avant de mesurer : INVALIDE, donc relancé, jamais pris pour un essai coupé.
    dossier = next(tmp_path.glob("*_CO-P1_b2"))
    assert (dossier / "INVALIDE").exists() and not (dossier / "TERMINE").exists()
    k8s = {"edge-a/edge": [{"name": "EDGE_TRAITEMENT", "value": "cloud"}],
           "edge-b/edge": [{"name": "EDGE_TRAITEMENT", "value": "cloud"}],
           "edge-a/camera": []}
    assert la.variables_manquantes(k8s, {"EDGE_TRAITEMENT": "cloud"}) == []
    # edge-b absent de l'essai : ses variables ne sont pas exigées.
    assert la.variables_manquantes({"edge-a/edge": k8s["edge-a/edge"]},
                                   {"EDGE_TRAITEMENT": "cloud"}) == []
    assert la.variables_manquantes({"edge-a/edge": k8s["edge-a/edge"]},
                                   {"EDGE_TRAITEMENT": "cloud"}, ("edge-a", "edge-b")) != []


def test_videos_md(tmp_path: Path) -> None:
    md = tmp_path / "videos.md"
    md.write_text("| edge-a | C1 | cam1.mp4 | " + "a" * 64 + " | 187,5 |\n"
                  "| edge-b | C6 | cam2.mp4 | à remplir | à remplir |\n")
    assert la.lire_videos(md) == {"edge-a": {"video": "C1", "fichier": "cam1.mp4",
                                             "sha256": "a" * 64, "duree_s": 187.5}}
    # Tableau du dépôt : C1 sur edge-a, C6 sur edge-b, empreintes complètes.
    depot = la.lire_videos(la.VIDEOS_MD)
    assert {e: (v["video"], v["fichier"]) for e, v in depot.items()} == {
        "edge-a": ("C1", "cam1.mp4"), "edge-b": ("C6", "cam2.mp4")}
    assert all(len(v["sha256"]) == 64 and v["duree_s"] > 0 for v in depot.values())
    assert la.controle_videos(VIDEOS, {"edge-a:cam1.mp4": "a" * 64, "cam2.mp4": "b" * 64}) == []


def test_instant_docker() -> None:
    assert instant_docker("2027-01-12T09:00:00.123456789Z") == pytest.approx(
        1799744400.123456, abs=1e-6)


def test_couverture_observation_sans_metriques_nomme_l_observation(tmp_path):
    # Sans machine d'observation, la raison d'invalidité doit nommer l'observation.
    raisons = la.couverture_observation(tmp_path, 0.0)
    assert len(raisons) == 1 and "observation" in raisons[0]

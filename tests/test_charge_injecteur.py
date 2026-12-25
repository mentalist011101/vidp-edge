"""Injecteur du test de charge (T5) : calendrier, requêtes de F4, envois contre un faux Cloud."""

from __future__ import annotations

import csv
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from experiments.charge import corpus
from experiments.charge import injecteur as inj
from tests.outils_charge import faux_buffer

T0 = 1_800_000_000.0


@pytest.fixture
def c1(tmp_path):
    dossier = tmp_path / "c1"
    corpus.extraire(faux_buffer(tmp_path / "buffer", blocs=2), dossier, blocs=2)
    return inj.Flux("C1", dossier, "charge-x-c1", corpus.verifier(dossier))


def test_calendrier_suit_le_rythme_et_l_ordre_du_contrat(c1):
    envois = inj.calendrier(c1, 0, T0, 60.0)
    # Vidéo à t0 ; 10 segments (6 s) × 2 variantes ; 2 blocs (30 s) × (brouillon, Opus).
    assert len(envois) == 1 + 20 + 4
    assert (envois[0].variante, envois[0].prevu) == ("video", T0)
    a_30 = [e.variante for e in envois if e.prevu == T0 + 30]
    assert a_30 == ["st", "360p", "opus", "480p"]  # vidéo, sous-titres, 360p, Opus, 480p
    seg = [e for e in envois if e.variante == "360p"]
    assert [e.prevu - T0 for e in seg[:3]] == [6, 12, 18]


def test_le_corpus_boucle_et_la_numerotation_continue(c1):
    envois = inj.calendrier(c1, 0, T0, 150.0)  # 2,5 boucles d'un corpus de 60 s
    seg = [e for e in envois if e.variante == "480p"]
    assert [e.numero for e in seg] == list(range(25))
    e12 = seg[12]
    assert (e12.boucle, e12.element["numero"]) == (1, 2)
    r = inj.requete(e12, c1, "edge-a", T0)
    assert r.chemin == "/api/v1/segments/edge-a/charge-x-c1/480p/12"
    assert r.entetes["X-VidP-Debut-S"] == "72.0"  # 60 s de boucle + 12 s
    assert r.entetes["X-VidP-Sha256"] == e12.element["sha256"]
    assert r.entetes["X-VidP-Produit"] == inj.iso(e12.prevu)
    assert r.corps == (c1.corpus / e12.element["fichier"]).read_bytes()


def test_video_et_sous_titres_portent_la_cle_de_l_essai(c1):
    envois = inj.calendrier(c1, 0, T0, 90.0)
    video = json.loads(inj.requete(envois[0], c1, "edge-a", T0).corps)
    assert (video["node"], video["video"], video["debut"]) == (
        "edge-a", "charge-x-c1", inj.iso(T0))
    st2 = next(e for e in envois if e.variante == "st" and e.numero == 2)  # 2e boucle
    r = inj.requete(st2, c1, "edge-a", T0)
    st = json.loads(r.corps)
    assert r.chemin == "/api/v1/sous-titres/edge-a/charge-x-c1/2"
    assert (st["bloc"], st["debut_s"], st["video"]) == (2, 60.0, "charge-x-c1")
    assert st["segments"][0]["debut_s"] == 61.5  # temps de vidéo décalés avec le bloc
    opus = inj.requete(next(e for e in envois if e.variante == "opus"), c1, "edge-a", T0)
    assert opus.chemin == "/api/v1/audio/edge-a/charge-x-c1/0"
    assert opus.entetes["Content-Type"] == "audio/ogg"


def test_identifiant_de_video_valide():
    assert inj.identifiant_video("charge-20261224T130000Z-2F-p1", "C6") == (
        "charge-20261224t130000z-2f-p1-c6")


class FauxCloud(BaseHTTPRequestHandler):
    recus: list[str] = []
    echecs: set[str] = set()  # chemins qui répondent 503 la première fois
    verrou = threading.Lock()

    def do_PUT(self):  # noqa: N802
        self.rfile.read(int(self.headers["Content-Length"]))
        with self.verrou:
            premier = self.path not in self.recus
            self.recus.append(self.path)
        code = 503 if premier and self.path in self.echecs else 201
        corps = json.dumps({"statut": "cree"} if code == 201 else {"erreur": "x"}).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def log_message(self, *args):
        pass


@pytest.fixture
def faux_cloud():
    FauxCloud.recus, FauxCloud.echecs = [], set()
    serveur = ThreadingHTTPServer(("127.0.0.1", 0), FauxCloud)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{serveur.server_port}"
    serveur.shutdown()


def test_executer_envoie_tout_reessaie_et_journalise(c1, tmp_path, faux_cloud):
    # Corpus accéléré : un segment toutes les 0,1 s, un bloc toutes les 0,5 s.
    rapide = inj.Flux("C1", c1.corpus, "charge-x-c1",
                      c1.manifeste | {"segment_s": 0.1, "bloc_audio_s": 0.5})
    c6 = inj.Flux("C6", c1.corpus, "charge-x-c6", rapide.manifeste)
    FauxCloud.echecs = {"/api/v1/segments/edge-a/charge-x-c6/360p/2"}
    cfg = inj.Config(faux_cloud, "edge-a", [rapide, c6], tmp_path / "sortie", duree_s=1.0,
                     vol_s=3.0, demarrage_s=0.1, essai_base_s=0.2)
    resume = inj.Injecteur(cfg).executer()

    prevus = 2 * (1 + 20 + 4)
    assert resume["envois_prevus"] == prevus
    assert resume["confirmes"] == prevus  # le 503 a été réessayé
    assert resume["tentatives"] == prevus + 1
    assert len(set(FauxCloud.recus)) == prevus
    assert resume["flux"]["C6"]["video"] == "charge-x-c6"
    lignes = [json.loads(li) for li in (tmp_path / "sortie" / inj.JOURNAL).read_text()
              .splitlines()]
    reessai = [li for li in lignes if li["cle"] == "edge-a/charge-x-c6/2/360p"]
    assert [(li["tentative"], li["code"]) for li in reessai] == [(1, 503), (2, 201)]
    assert json.loads((tmp_path / "sortie" / inj.RESUME).read_text())["invalide"] == []
    # Format lu par l'analyseur (#247) : sept colonnes, statut vide si l'appel n'a pas abouti.
    with (tmp_path / "sortie" / inj.CSV).open(newline="") as f:
        csv_lignes = list(csv.DictReader(f))
    assert list(csv_lignes[0]) == ["cle", "flux", "variante", "prevu", "debut", "fin", "statut"]
    assert len(csv_lignes) == len(lignes)
    assert [li["statut"] for li in csv_lignes if li["cle"] == "edge-a/charge-x-c6/2/360p"] == [
        "503", "201"]


def test_un_envoi_en_retard_rend_l_essai_invalide(c1, tmp_path):
    i = inj.Injecteur(inj.Config("http://127.0.0.1:9", "edge-a", [c1], tmp_path, 60, 10))
    i.t0 = i.fin_envois = i.fin_vol = T0
    i._lignes = [
        {"cle": "a", "variante": "360p", "tentative": 1, "retard_s": 0.2, "code": 201},
        {"cle": "b", "variante": "480p", "tentative": 1, "retard_s": 1.7, "code": 201},
        {"cle": "c", "variante": "480p", "tentative": 2, "retard_s": 9.0, "code": 201},
    ]
    r = i.resume()
    assert r["en_retard"] == 1  # un nouvel essai n'est pas tenu au calendrier
    assert r["retard_max_s"] == 1.7
    assert "pire : b, 1.700 s" in r["invalide"][0]


def test_connexion_perimee_refaite_aussitot_une_fois(c1, tmp_path, monkeypatch):
    i = inj.Injecteur(inj.Config("http://127.0.0.1:9", "edge-a", [c1], tmp_path, 60, 10))
    reponses = [inj.CloudInjoignable("BrokenPipeError: [Errno 32] Broken pipe"),
                (201, b'{"statut": "cree"}'),
                inj.CloudInjoignable("TimeoutError: timed out")]

    def put(r):
        rep = reponses.pop(0)
        if isinstance(rep, Exception):
            raise rep
        return rep

    monkeypatch.setattr(i.client, "put", put)
    i.t0, i.fin_vol, i._en_vol = T0, 0.0, 2
    i._journal = (tmp_path / "j.jsonl").open("w")
    envois = inj.calendrier(c1, 0, T0, 12.0)
    i._envoyer(envois[1])  # connexion périmée : refaite, confirmée
    i._envoyer(envois[2])  # délai dépassé : pas refait aussitôt
    i._journal.close()
    a, b = i._lignes
    assert (a["code"], a["reconnexion"], a["erreur"]) == (201, True, None)
    assert (b["code"], b["reconnexion"]) == (None, False) and "timed out" in b["erreur"]

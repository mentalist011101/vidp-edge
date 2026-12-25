"""Corpus du test de charge (T5) : extraction depuis le buffer d'un Edge, empreintes."""

from __future__ import annotations

import json

import pytest

from experiments.charge import corpus
from tests.outils_charge import VIDEO, faux_buffer


def test_extraire_garde_les_blocs_complets_ramenes_a_zero(tmp_path):
    buffer = faux_buffer(tmp_path / "buffer", blocs=4)
    m = corpus.extraire(buffer, tmp_path / "c1", blocs=2, premier_bloc=1)

    assert m["source"] == {"node": "edge-a", "video": VIDEO, "premier_bloc": 1}
    assert (m["blocs"], m["segments"], m["duree_s"]) == (2, 10, 60)
    # Par bloc : 5 segments × 2 variantes, un Opus, un brouillon.
    assert len(m["elements"]) == 2 * (10 + 2)
    seg = {(e["variante"], e["numero"]): e for e in m["elements"]}
    assert seg[("360p", 0)]["debut_s"] == 0.0  # le segment 5 de la vidéo devient le 0
    assert seg[("480p", 9)]["debut_s"] == 54.0
    assert seg[("opus", 1)]["debut_s"] == 30.0
    assert (tmp_path / "c1" / seg[("360p", 0)]["fichier"]).read_bytes().startswith(b"ts 360p 5")
    assert json.loads((tmp_path / "c1" / "video.json").read_text())["video"] == VIDEO
    assert corpus.verifier(tmp_path / "c1")["empreinte"] == m["empreinte"]


def test_un_bloc_incomplet_est_refuse(tmp_path):
    buffer = faux_buffer(tmp_path / "buffer", blocs=2, sans={("segment", "480p", 7)})
    with pytest.raises(ValueError, match="bloc 1 incomplet"):
        corpus.extraire(buffer, tmp_path / "c1", blocs=2)


def test_il_faut_le_mode_ef(tmp_path):
    buffer = faux_buffer(tmp_path / "buffer", traitement="cloud")
    with pytest.raises(ValueError, match="mode EF"):
        corpus.extraire(buffer, tmp_path / "c1", blocs=1)


def test_une_sortie_non_vide_n_est_pas_ecrasee(tmp_path):
    buffer = faux_buffer(tmp_path / "buffer")
    (tmp_path / "c1").mkdir()
    (tmp_path / "c1" / "x").write_text("x")
    with pytest.raises(ValueError, match="pas vide"):
        corpus.extraire(buffer, tmp_path / "c1", blocs=1)


def test_verifier_detecte_un_fichier_modifie(tmp_path):
    corpus.extraire(faux_buffer(tmp_path / "buffer"), tmp_path / "c1", blocs=1)
    (tmp_path / "c1" / "480p" / "seg_000002.ts").write_bytes(b"autre")
    with pytest.raises(ValueError, match="seg_000002"):
        corpus.verifier(tmp_path / "c1")


def test_ligne_de_commande(tmp_path, capsys):
    buffer = faux_buffer(tmp_path / "buffer")
    assert corpus.main([str(buffer), str(tmp_path / "c1"), "--blocs", "3"]) == 0
    assert json.loads(capsys.readouterr().out)["blocs"] == 3
    assert corpus.main([str(buffer), str(tmp_path / "c2"), "--blocs", "9"]) == 1

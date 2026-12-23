"""Schémas du contrat (common/contrat.py) : exemples valides, champs inconnus refusés."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from common.contrat import Descripteur, EtatDecoupeur, SousTitres, VideoMeta
from common.fichiers import ecrire_json
from common.ids import EventId

EXEMPLES = Path(__file__).resolve().parent.parent / "common" / "exemples"
SCHEMAS = {
    "video.json": VideoMeta,
    "etat.json": EtatDecoupeur,
    "descripteur-segment.json": Descripteur,
    "descripteur-original.json": Descripteur,
    "descripteur-opus.json": Descripteur,
    "sous-titres.json": SousTitres,
}


@pytest.mark.parametrize("nom", sorted(SCHEMAS))
def test_exemple_valide_et_relu_a_l_identique(nom: str, tmp_path: Path) -> None:
    modele = SCHEMAS[nom].model_validate_json((EXEMPLES / nom).read_text())
    ecrire_json(tmp_path / nom, modele)
    relu = json.loads((tmp_path / nom).read_text())
    assert relu["schema"] == 1
    assert SCHEMAS[nom].model_validate(relu) == modele


def test_champ_inconnu_refuse() -> None:
    donnees = json.loads((EXEMPLES / "video.json").read_text())
    donnees["inconnu"] = 1
    with pytest.raises(ValidationError):
        VideoMeta.model_validate(donnees)


def test_cle_du_descripteur_doit_correspondre_aux_champs() -> None:
    donnees = json.loads((EXEMPLES / "descripteur-segment.json").read_text())
    donnees["numero"] += 1
    with pytest.raises(ValidationError, match="cle"):
        Descripteur.model_validate(donnees)


def test_nom_de_fichier_du_descripteur() -> None:
    d = Descripteur.model_validate_json((EXEMPLES / "descripteur-segment.json").read_text())
    assert d.nom_fichier() == d.cle.replace("/", "__") + ".json"
    assert "/" not in d.nom_fichier()


def test_descripteur_d_original_jamais_envoye_a_sa_propre_cle() -> None:
    d = Descripteur.model_validate_json((EXEMPLES / "descripteur-original.json").read_text())
    assert d.type == "original" and d.variante == "original"
    assert d.cle == f"{d.node}/{d.video}/{d.numero}/original"


def test_etat_ecrit_avant_les_originaux_reste_lisible() -> None:
    donnees = json.loads((EXEMPLES / "etat.json").read_text())
    del donnees["prochain_original"]
    for reprise in donnees["reprises"]:
        del reprise["premier_original"]
    etat = EtatDecoupeur.model_validate(donnees)
    assert etat.prochain_original == 0
    assert all(r.premier_original == 0 for r in etat.reprises)


def test_bloc_opus_a_sa_propre_cle_distincte_du_wav() -> None:
    d = Descripteur.model_validate_json((EXEMPLES / "descripteur-opus.json").read_text())
    assert (d.type, d.variante) == ("audio", "opus")
    assert d.cle == f"{d.node}/{d.video}/{d.numero}/opus"
    assert d.cle != EventId(d.node, d.video, d.numero, "audio").key()


def fin(**changes: object) -> dict:
    donnees = {"schema": 1, "type": "fin", "variante": "fin", "node": "edge-a", "video": "cam1-x",
               "cle": "edge-a/cam1-x/-/fin", "fichier": "videos/cam1-x/fin.json", "octets": 48,
               "sha256": "0" * 64, "produit": "2026-12-23T14:42:31.009Z"}
    return {**donnees, **changes}


def test_descripteur_de_fin() -> None:
    """Contrat, section 5 (2026-12-23) : clé edge-a/<video>/-/fin, sans numéro."""
    d = Descripteur.model_validate(fin())
    assert d.cle == EventId("edge-a", "cam1-x", variante="fin").key()
    assert d.nom_fichier() == "edge-a__cam1-x__-__fin.json"


@pytest.mark.parametrize("changes", [
    {"variante": None, "cle": "edge-a/cam1-x/-/-"},  # type fin sans variante fin
    {"type": "video"},  # variante fin sur un autre type
    {"numero": 3, "cle": "edge-a/cam1-x/3/fin"},  # une fin n'a pas de numéro
    {"cle": "edge-a/cam1-x/fin"},  # clé hors du format en quatre champs
])
def test_descripteur_de_fin_incoherent_refuse(changes: dict) -> None:
    with pytest.raises(ValidationError):
        Descripteur.model_validate(fin(**changes))


def test_traitement_par_defaut_edge_et_cloud_accepte() -> None:
    donnees = json.loads((EXEMPLES / "video.json").read_text())
    assert "traitement" not in donnees  # video.json écrit avant le champ : toujours lisible
    assert VideoMeta.model_validate(donnees).traitement == "edge"
    assert VideoMeta.model_validate(donnees | {"traitement": "cloud"}).traitement == "cloud"
    with pytest.raises(ValidationError):
        VideoMeta.model_validate(donnees | {"traitement": "hybride"})

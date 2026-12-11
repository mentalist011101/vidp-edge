"""Schémas du contrat (common/contrat.py) : exemples valides, champs inconnus refusés."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from common.contrat import Descripteur, EtatDecoupeur, SousTitres, VideoMeta
from common.fichiers import ecrire_json

EXEMPLES = Path(__file__).resolve().parent.parent / "common" / "exemples"
SCHEMAS = {
    "video.json": VideoMeta,
    "etat.json": EtatDecoupeur,
    "descripteur-segment.json": Descripteur,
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

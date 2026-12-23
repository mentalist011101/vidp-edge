"""Structure du déploiement Ansible (S5-4 a). Le playbook est joué pour de vrai par le job
« Ansible » de la CI ; ces tests vérifient seulement la cohérence des fichiers."""

import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

RACINE = Path(__file__).resolve().parents[1]
ANSIBLE = RACINE / "deploy" / "ansible"
GROUPES = {"edge", "cloud", "observation"}


def hotes_par_groupe(inventaire: Path) -> dict[str, set[str]]:
    groupes = yaml.safe_load(inventaire.read_text())["all"]["children"]
    return {nom: set(g["hosts"]) for nom, g in groupes.items()}


@pytest.mark.parametrize("inventaire", sorted((ANSIBLE / "inventaires").glob("*.yml")),
                         ids=lambda p: p.stem)
def test_inventaire_a_les_trois_roles(inventaire: Path) -> None:
    groupes = hotes_par_groupe(inventaire)
    assert set(groupes) == GROUPES
    assert len(groupes["cloud"]) == 1 and len(groupes["observation"]) == 1
    assert groupes["edge"]


@pytest.mark.parametrize(("nom", "machines"), [("exemple-4-machines", 4),
                                               ("exemple-3-machines", 3),
                                               ("exemple-2-machines", 2)])
def test_replis_de_d2(nom: str, machines: int) -> None:
    groupes = hotes_par_groupe(ANSIBLE / "inventaires" / f"{nom}.yml")
    assert len(set().union(*groupes.values())) == machines


def test_versions_et_empreintes() -> None:
    variables = yaml.safe_load((ANSIBLE / "group_vars" / "all.yml").read_text())
    assert variables["k3s_version"] == "v1.35.11+k3s1"  # version du banc S2-6
    assert set(variables["k3s_empreintes"]) == {"k3s", "images", "install"}
    for empreinte in variables["k3s_empreintes"].values():
        assert re.fullmatch(r"[0-9a-f]{64}", empreinte)
    assert "k3s_jeton" not in variables  # secret : Ansible Vault (D9)
    for ligne in (ANSIBLE / "requirements.txt").read_text().splitlines():
        if ligne and not ligne.startswith("#"):
            assert "==" in ligne, ligne


def test_chrony_utilise_les_fichiers_de_l_observabilite() -> None:
    defauts = (ANSIBLE / "roles" / "chrony" / "defaults" / "main.yml").read_text()
    assert "observability/chrony" in defauts
    for nom in ("observation.conf", "noeud.conf"):
        assert (RACINE / "observability" / "chrony" / nom).is_file()
    assert "confdir /etc/chrony/conf.d" in (
        RACINE / "observability" / "chrony" / "observation.conf").read_text()


def test_pare_feu_ouvre_ntp_a_l_observation() -> None:
    defauts = yaml.safe_load((ANSIBLE / "roles" / "pare_feu" / "defaults" / "main.yml").read_text())
    assert {"port": "123", "proto": "udp"} in defauts["pare_feu_internes"]["observation"]
    assert {"port": "6443", "proto": "tcp"} in defauts["pare_feu_internes"]["cloud"]

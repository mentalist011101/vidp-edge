"""Vérification des droits des conteneurs du Cloud (cloud/verifier_droits.py, D9, S5-2).

Sans Docker : lecture de la sonde, contrôles, tableau, et contrôle statique de
docker-compose.dev.yml et de cloud/Dockerfile. L'essai sur des conteneurs lancés est fait par
la CI « Droits des conteneurs du Cloud » (.github/workflows/droits-cloud.yml).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from cloud.verifier_droits import (
    SERVICES,
    config_durcie,
    dossiers_en_ecriture,
    evaluer,
    lire_sonde,
    main,
    tableau,
)

RACINE = Path(__file__).resolve().parents[2]

SONDE_DURCIE = """10001
Uid:\t10001\t10001\t10001\t10001
CapEff:\t0000000000000000
CapBnd:\t0000000000000000
NoNewPrivs:\t1
REFUSE
"""
SONDE_NUE = """0
Uid:\t70\t70\t70\t70
CapEff:\t0000000000000000
CapBnd:\t00000000a80425fb
NoNewPrivs:\t0
ECRIT
"""
INSPECT_DURCI = {
    "Config": {"User": "10001"},
    "HostConfig": {"ReadonlyRootfs": True, "Privileged": False, "PidsLimit": 256,
                   "Tmpfs": {"/tmp": ""}},  # noqa: S108  (configuration lue, aucun fichier)
    "Mounts": [{"Destination": "/data/media", "RW": True},
               {"Destination": "/data/travail", "RW": True},
               {"Destination": "/etc/config", "RW": False}],
}
INSPECT_NU = {"Config": {"User": ""}, "HostConfig": {"ReadonlyRootfs": False, "PidsLimit": 0},
              "Mounts": []}


def test_lire_sonde() -> None:
    assert lire_sonde(SONDE_DURCIE) == {"uid": 10001, "uid_pid1": 10001, "cap_eff": 0,
                                       "cap_bnd": 0, "no_new_privs": True,
                                       "ecriture_refusee": True, "non_inscriptibles": []}
    nue = lire_sonde(SONDE_NUE)
    assert nue["cap_bnd"] == 0xA80425FB and not nue["ecriture_refusee"]


def test_lire_sonde_vide() -> None:
    with pytest.raises(ValueError, match="vide"):
        lire_sonde("\n")


def test_dossiers_en_ecriture() -> None:
    assert dossiers_en_ecriture(INSPECT_DURCI) == ["/data/media", "/data/travail",
                                                   "/tmp (tmpfs)"]  # noqa: S108


def test_conteneur_durci_conforme() -> None:
    d = evaluer("cloud", INSPECT_DURCI, lire_sonde(SONDE_DURCIE))
    assert d.echecs == []
    ligne = tableau([d]).splitlines()[-1]
    assert "| `cloud` | 10001 (10001) | oui | aucune | oui | 256 |" in ligne
    assert ligne.endswith("| conforme |")


def test_conteneur_nu_tout_signale() -> None:
    d = evaluer("nu", INSPECT_NU, lire_sonde(SONDE_NUE))
    assert d.echecs == ["processus root", "racine accessible en écriture",
                        "capacités non retirées", "élévation de privilèges possible"]
    ligne = tableau([d]).splitlines()[-1]
    assert "processus 1 : 70" in ligne and "**illimité**" in ligne


def test_racine_en_ecriture_malgre_la_configuration() -> None:
    # Configuration lue « lecture seule » mais essai d'écriture réussi : échec quand même.
    d = evaluer("cloud", INSPECT_DURCI, lire_sonde(SONDE_DURCIE.replace("REFUSE", "ECRIT")))
    assert d.echecs == ["racine accessible en écriture"]


def test_volume_non_inscriptible() -> None:
    sonde = lire_sonde(SONDE_DURCIE + "NONINSCRIPTIBLE /data/media\n")
    d = evaluer("cloud-worker", INSPECT_DURCI, sonde)
    assert d.echecs == ["volume non inscriptible : /data/media"]


def test_conteneur_absent(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr("cloud.verifier_droits._docker", lambda *a: "")
    assert main(["-p", "essai", "cloud"]) == 1
    assert "| `cloud` | — | — | — | — | — | — | **conteneur absent** |" in capsys.readouterr().out


def test_verifier_avec_docker_simule(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    import json

    reponses = {"compose": "abc123\n", "inspect": json.dumps([INSPECT_DURCI]),
                "exec": SONDE_DURCIE}
    appels = []

    def docker(*args: str) -> str:
        appels.append(args)
        return reponses[args[0]]

    monkeypatch.setattr("cloud.verifier_droits._docker", docker)
    assert main(["cloud", "cloud-worker"]) == 0
    # Les volumes en écriture (pas les tmpfs) sont passés à la sonde.
    assert appels[2][-3:] == ("sonde", "/data/media", "/data/travail")
    assert capsys.readouterr().out.count("| conforme |") == 2


@pytest.mark.parametrize(("service", "ecarts"), [
    ({"read_only": True, "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
      "pids_limit": 256, "user": "postgres"}, []),
    ({}, ["read_only absent", "cap_drop ALL absent", "no-new-privileges absent",
          "pids_limit absent"]),
    ({"read_only": True, "cap_drop": ["ALL"], "cap_add": ["NET_ADMIN"], "privileged": True,
      "security_opt": ["no-new-privileges=true"], "pids_limit": 64, "user": "0:0"},
     ["cap_add ['NET_ADMIN']", "privileged", "user root"]),
])
def test_config_durcie(service: dict, ecarts: list[str]) -> None:
    assert config_durcie(service) == ecarts


def test_compose_de_dev_durci_pour_le_cloud() -> None:
    # Les ancres YAML (<<: *hardening) sont résolues par le chargeur.
    services = yaml.safe_load((RACINE / "docker-compose.dev.yml").read_text())["services"]
    for nom in SERVICES:
        assert config_durcie(services[nom]) == [], nom


def test_dockerfile_non_root_dans_chaque_image() -> None:
    texte = (RACINE / "cloud" / "Dockerfile").read_text()
    etapes = re.split(r"^FROM .* AS (\w+)$", texte, flags=re.MULTILINE)
    images = dict(zip(etapes[1::2], etapes[2::2], strict=True))
    assert set(images) == {"deps", "worker", "api"}
    for nom in ("worker", "api"):
        utilisateurs = re.findall(r"^USER (\S+)$", images[nom], flags=re.MULTILINE)
        assert utilisateurs == ["10001"], nom

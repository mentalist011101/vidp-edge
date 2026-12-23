"""Pilote k3s : procédure de remise à zéro (#187) et accès à l'observation, sans machine."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from experiments.essai import lancer as la
from experiments.essai.pilote import TABLES, PiloteK3s, Resultat

HOTES = {"edge-a": "10.0.0.11", "edge-b": "10.0.0.12", "cloud": "10.0.0.20",
         "observation": "10.0.0.30"}


class Enregistreur:
    def __init__(self) -> None:
        self.appels: list[list[str]] = []

    def __call__(self, argv: list[str], entree: bytes | None = None,
                 delai_s: float = 120) -> Resultat:
        self.appels.append(argv)
        return Resultat(0, b"")


def _pilote(executer: Enregistreur, **kw) -> PiloteK3s:
    return PiloteK3s(hotes=HOTES, cartes={"edge-a": "ens3", "edge-b": "ens3"},
                     executer=executer, **kw)


def test_remise_a_zero_suit_l_ordre_convenu():
    ex = Enregistreur()
    _pilote(ex, remettre_variables=["ansible-playbook", "site.yml"]).remise_a_zero(
        {"EDGE_TRAITEMENT": "edge", "EDGE_POLITIQUE_RETARD_HAUT_S": 1000000000})

    # 1. Ansible avec les variables du mode, toutes en chaînes (env d'un conteneur).
    assert ex.appels[0][:2] == ["ansible-playbook", "site.yml"]
    mode = json.loads(ex.appels[0][-1])
    assert mode == {"edge_env_essai": {"EDGE_TRAITEMENT": "edge",
                                        "EDGE_POLITIQUE_RETARD_HAUT_S": "1000000000"}}
    # 2. Le reste passe par SSH sur le Cloud.
    distants = [a[-1] for a in ex.appels[1:]]
    assert all(a[0] == "ssh" and a[-2] == "ubuntu@10.0.0.20" for a in ex.appels[1:])

    def rang(motif: str) -> int:
        return next(i for i, c in enumerate(distants) if motif in c)

    assert "postgres" not in distants[rang("scale")]  # Postgres reste en marche
    assert rang("scale") < rang("--for=delete") < rang("TRUNCATE") < rang("delete pvc") \
        < rang("apply -f") < rang("rollout status")
    assert all(t in distants[rang("TRUNCATE")] for t in TABLES)
    assert "schema_migrations" not in distants[rang("TRUNCATE")]
    pvc = distants[rang("delete pvc")]
    assert all(v in pvc for v in ("edge-a-buffer", "edge-b-buffer", "cloud-media",
                                  "cloud-travail"))
    assert "postgres-donnees" not in pvc
    assert "/var/lib/rancher/k3s/server/manifests/vidp.yaml" in distants[rang("apply -f")]
    # Plus aucun effacement de dossier à la main sur les nœuds.
    assert not any("find " in c or "rm -" in c for c in distants)


def test_remise_a_zero_s_arrete_si_ansible_echoue():
    class Echec(Enregistreur):
        def __call__(self, argv, entree=None, delai_s=120):
            super().__call__(argv, entree, delai_s)
            return Resultat(2, b"", "fatal: vault")

    ex = Echec()
    with pytest.raises(RuntimeError, match="Ansible"):
        _pilote(ex, remettre_variables=["ansible-playbook"]).remise_a_zero({"A": "1"})
    assert len(ex.appels) == 1  # rien n'est remis à zéro dans un mode inconnu


def test_observation_injoignable_rend_l_essai_invalide(tmp_path: Path):
    class Injoignable:
        def observation(self):
            raise RuntimeError("tunnel SSH vers l'observation : refusé")

    d = la.Deroule(phases={"chauffe": (0.0, 1.0), "vidange": (2.0, 3.0)})
    la._exporter_depuis_observation(tmp_path, Injoignable(), d)
    assert d.invalide == ["accès à l'observation : tunnel SSH vers l'observation : refusé"]


def test_remise_a_zero_accepte_l_absence_de_pod():
    class SansPod(Enregistreur):
        def __call__(self, argv, entree=None, delai_s=120):
            super().__call__(argv, entree, delai_s)
            if "--for=delete" in argv[-1]:
                return Resultat(1, b"", "error: no matching resources found")
            return Resultat(0, b"")

    ex = SansPod()
    _pilote(ex).remise_a_zero({})
    assert any("rollout status" in a[-1] for a in ex.appels)


def test_edge_b_facultatif_et_absent_par_defaut():
    # Campagne (point 1, #207) : edge-a seul ; ni scale, ni PVC, ni caméra de edge-b.
    ex = Enregistreur()
    un = PiloteK3s(hotes={k: v for k, v in HOTES.items() if k != "edge-b"},
                   cartes={"edge-a": "ens3"}, executer=ex)
    assert un.edges == ("edge-a",)
    un.remise_a_zero({})
    distants = " ".join(a[-1] for a in ex.appels)
    assert "edge-a-buffer" in distants and "edge-b" not in distants
    # Répétition à deux Edge : edge-b dans les hôtes.
    assert _pilote(Enregistreur()).edges == ("edge-a", "edge-b")


def test_edges_mal_decrits_refuses(tmp_path: Path):
    from experiments.essai.pilote import PiloteCompose

    with pytest.raises(ValueError, match="carte"):
        PiloteK3s(hotes=HOTES, cartes={"edge-a": "ens3"}, executer=Enregistreur())
    with pytest.raises(ValueError, match="obligatoire"):
        PiloteCompose(tmp_path, edges=("edge-b",))
    assert "edge-b" not in PiloteCompose(tmp_path).services
    assert "edge-b" in PiloteCompose(tmp_path, edges=("edge-a", "edge-b")).services

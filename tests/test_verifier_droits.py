"""Tests de deploy/ansible/verifier_droits.py (droits réels des conteneurs, D9, S5-2)."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "verifier_droits", RACINE / "deploy" / "ansible" / "verifier_droits.py")
assert _spec and _spec.loader
verifier = importlib.util.module_from_spec(_spec)
sys.modules["verifier_droits"] = verifier
_spec.loader.exec_module(verifier)

BPF_PERFMON = (1 << 39) | (1 << 38)


def processus(proc: Path, pid: int, uid: int, cap: int, racine: str = "ro",
              nnp: int = 1, seccomp: int = 2) -> None:
    dossier = proc / str(pid)
    dossier.mkdir(parents=True)
    (dossier / "status").write_text(
        f"Name:\tx\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\nCapEff:\t{cap:016x}\n"
        f"NoNewPrivs:\t{nnp}\nSeccomp:\t{seccomp}\n")
    (dossier / "mountinfo").write_text(
        "1 0 0:1 / / rw,relatime - overlay overlay rw\n"   # montage de base, recouvert
        f"2 1 0:2 / / {racine},relatime - overlay overlay rw\n"
        "3 2 0:3 / /tmp rw - tmpfs tmpfs rw\n")


def faux_crictl(conteneurs: list[tuple[str, str, str, int]]):
    """conteneurs : (espace, pod, nom, pid)."""
    def executer(commande):
        if commande[2] == "ps":
            return json.dumps({"containers": [
                {"id": str(i), "metadata": {"name": nom},
                 "labels": {"io.kubernetes.pod.namespace": espace,
                            "io.kubernetes.pod.name": pod,
                            "io.kubernetes.container.name": nom}}
                for i, (espace, pod, nom, _) in enumerate(conteneurs)]})
        return json.dumps({"info": {"pid": conteneurs[int(commande[3])][3]}})
    return executer


def test_noeud_edge_conforme(tmp_path, capsys) -> None:
    processus(tmp_path, 10, 10001, 0)
    processus(tmp_path, 11, 10001, 0)
    processus(tmp_path, 12, 0, BPF_PERFMON)
    processus(tmp_path, 13, 0, 0)
    executer = faux_crictl([("vidp", "edge-a-1", "edge", 10), ("vidp", "edge-a-1", "camera", 11),
                            ("vidp", "edge-a-ebpf-1", "ebpf", 12),
                            ("vidp", "fluent-bit-x", "fluent-bit", 13),
                            ("kube-system", "coredns", "coredns", 99)])
    code = verifier.main(["--requis", "edge,camera,ebpf,fluent-bit"], executer, tmp_path)
    sortie = capsys.readouterr().out
    assert code == 0, sortie
    assert "coredns" not in sortie   # autre espace de noms : ignoré
    assert "| `ebpf` | 0 | BPF, PERFMON | oui | oui | filtre | conforme (exception" in sortie


@pytest.mark.parametrize(("nom", "uid", "cap", "racine", "nnp", "seccomp", "ecart"), [
    ("edge", 0, 0, "ro", 1, 2, "root"),
    ("edge", 10001, 1 << 12, "ro", 1, 2, "capacités ['NET_ADMIN']"),
    ("edge", 10001, 0, "rw", 1, 2, "racine en écriture"),
    ("edge", 10001, 0, "ro", 0, 2, "no_new_privs absent"),
    ("edge", 10001, 0, "ro", 1, 0, "seccomp absent"),
    ("ebpf", 0, BPF_PERFMON | (1 << 21), "ro", 1, 2, "SYS_ADMIN"),   # ancien mode privilégié
    ("fluent-bit", 0, 1 << 2, "ro", 1, 2, "DAC_READ_SEARCH"),
])
def test_ecarts(tmp_path, capsys, nom, uid, cap, racine, nnp, seccomp, ecart) -> None:
    processus(tmp_path, 20, uid, cap, racine, nnp, seccomp)
    code = verifier.main([], faux_crictl([("vidp", "p", nom, 20)]), tmp_path)
    assert code == 1
    assert ecart in capsys.readouterr().out


def test_conteneur_requis_absent(tmp_path, capsys) -> None:
    """Un exporteur eBPF qui redémarre en boucle n'est pas « en marche » : c'est un échec."""
    processus(tmp_path, 30, 10001, 0)
    code = verifier.main(["--requis", "edge,ebpf"], faux_crictl([("vidp", "p", "edge", 30)]),
                         tmp_path)
    assert code == 1
    assert "absents ou arrêtés : ebpf" in capsys.readouterr().err


def test_aucun_conteneur(tmp_path) -> None:
    assert verifier.main([], faux_crictl([]), tmp_path) == 1

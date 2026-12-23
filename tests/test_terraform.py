"""Cohérence du module Terraform des VM de test (S5-4 c) avec Ansible et la CI."""

import re
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[1]
TF = RACINE / "deploy" / "terraform"
WORKFLOW = RACINE / ".github" / "workflows" / "vm.yml"
GROUPES = {"edge", "cloud", "observation"}


def machines(texte: str) -> dict[str, tuple[list[str], str]]:
    """Machines déclarées (`nom = { groupes = [...], adresse = "..." ... }`)."""
    motif = re.compile(
        r'^\s*([\w-]+)\s*=\s*\{\s*groupes\s*=\s*\[([^\]]*)\],\s*adresse\s*=\s*"([\d.]+)"', re.M
    )
    return {
        nom: ([g.strip().strip('"') for g in groupes.split(",") if g.strip()], adresse)
        for nom, groupes, adresse in motif.findall(texte)
    }


def test_machines_par_defaut_et_ci_couvrent_les_roles() -> None:
    for fichier in (TF / "variables.tf", TF / "ci.tfvars", TF / "codespace.tfvars",
                    TF / "deux-machines.tfvars", TF / "codespace-deux-edge.tfvars"):
        decl = machines(fichier.read_text())
        assert decl, fichier
        groupes = [g for gs, _ in decl.values() for g in gs]
        assert set(groupes) == GROUPES, fichier
        assert groupes.count("cloud") == 1, fichier
        adresses = [a for _, a in decl.values()]
        assert len(set(adresses)) == len(adresses), fichier
        assert all(a.startswith("10.77.0.") for a in adresses), fichier


def test_adresses_du_workflow_conformes_a_ci_tfvars() -> None:
    decl = machines((TF / "ci.tfvars").read_text())
    adresses = {nom: a for nom, (_, a) in decl.items()}
    texte = WORKFLOW.read_text().replace("\\.", ".")  # adresses échappées dans les grep
    assert adresses["cloud"] in texte
    assert adresses["observation"] in texte
    assert "segments/$edge/" in texte and "edges: edge-a" in texte and "edge-a" in adresses


def test_versions_epinglees() -> None:
    versions = (TF / "versions.tf").read_text()
    assert re.search(r'version\s*=\s*"\d+\.\d+\.\d+"', versions)
    verrou = (TF / ".terraform.lock.hcl").read_text()
    assert 'version     = "0.8.3"' in verrou
    script = (TF / "preparer_hote.sh").read_text()
    env = dict(re.findall(r"^([A-Z0-9_]+)=(\S+)", script, re.M))
    for cle in ("TERRAFORM_SHA256", "UBUNTU_SHA256", "COSIGN_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", env[cle]), cle
    assert "release-" in env["UBUNTU_IMAGE"] and "/current/" not in env["UBUNTU_IMAGE"]
    assert "preparer_hote.sh" in WORKFLOW.read_text()


def test_codespace_conforme_au_protocole() -> None:
    """PROTOCOLE.md point 1 : edge-a 2/4, cloud 2/4 (#58), observation 1/1,5."""
    texte = (TF / "codespace.tfvars").read_text()
    attendu = {"edge-a": ("2", "4096"), "cloud": ("2", "4096"), "observation": ("1", "1536")}
    for nom, (vcpu, memoire) in attendu.items():
        ligne = next(lg for lg in texte.splitlines() if lg.strip().startswith(nom + " "))
        assert f"vcpu = {vcpu}," in ligne and f"memoire_mo = {memoire}" in ligne, ligne


def test_variantes_du_workflow() -> None:
    matrice = yaml.safe_load(WORKFLOW.read_text())["jobs"]["vm"]["strategy"]["matrix"]["include"]
    assert {v["tfvars"] for v in matrice} == {
        "ci.tfvars", "codespace.tfvars", "deux-machines.tfvars", "codespace-deux-edge.tfvars"}
    suivis = __import__("subprocess").run(
        ["git", "ls-files", "deploy/terraform"], cwd=RACINE, capture_output=True, text=True,
        check=True).stdout.split()
    for v in matrice:
        assert f"deploy/terraform/{v['tfvars']}" in suivis, f"{v['tfvars']} absent de Git"


def test_etat_et_inventaire_genere_ignores() -> None:
    ignores = (RACINE / ".gitignore").read_text().splitlines()
    for motif in ("deploy/terraform/.terraform/", "deploy/terraform/*.tfstate*",
                  "deploy/terraform/epinglage.auto.tfvars.json",
                  "deploy/ansible/inventaires/terraform.yml"):
        assert motif in ignores


def test_deux_edge_pour_les_repetitions() -> None:
    """T4 : edge-a (C1, cam1) et edge-b (C6, cam2), plus le Cloud et l'observation."""
    decl = machines((TF / "codespace-deux-edge.tfvars").read_text())
    assert [n for n, (g, _) in decl.items() if g == ["edge"]] == ["edge-a", "edge-b"]
    matrice = yaml.safe_load(WORKFLOW.read_text())["jobs"]["vm"]["strategy"]["matrix"]["include"]
    variante = next(v for v in matrice if v["tfvars"] == "codespace-deux-edge.tfvars")
    assert variante["edges"].split() == ["edge-a", "edge-b"]
    assert "edge-b:edge" in variante["metriques"] and "edge-b:ebpf" in variante["metriques"]

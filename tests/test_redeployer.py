"""Redéploiement chronométré (S5-4 c3, deploy/redeployer.py), commandes simulées."""

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("redeployer", RACINE / "deploy" / "redeployer.py")
redeployer = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = redeployer
_spec.loader.exec_module(redeployer)

INVENTAIRE = "all:\n  children:\n    edge: {hosts: {edge-a: {}}}\n"
NGINX_SANS = 'cloud | CHANGED | rc=0 >>\n10.77.0.11 "GET /healthz HTTP/1.1" 200 2\n'
NGINX_AVEC = NGINX_SANS + '10.77.0.11 "PUT /api/v1/segments/edge-a/cam1/3/360p HTTP/1.1" 201 12\n'


class Horloge:
    """Avance d'une seconde à chaque lecture."""

    def __init__(self) -> None:
        self.instant = datetime(2026, 12, 23, 21, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.instant += timedelta(seconds=1)
        return self.instant


def fabriquer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, echec: str | None = None,
              nginx: list[str] | None = None, **options: object):
    ansible = tmp_path / "ansible"
    (ansible / "inventaires").mkdir(parents=True, exist_ok=True)
    terraform = tmp_path / "terraform"
    terraform.mkdir(exist_ok=True)
    (terraform / "codespace.tfvars").write_text('machines = {}\n')
    monkeypatch.setattr(redeployer, "ANSIBLE", ansible)
    monkeypatch.setattr(redeployer, "TERRAFORM", terraform)
    cle = tmp_path / "vidp"
    cle.with_suffix(".pub").write_text("ssh-ed25519 AAAA test\n")
    secrets = tmp_path / "secrets.yml"
    secrets.write_text("postgres_mot_de_passe: ne-doit-pas-sortir\n")
    lancees: list[list[str]] = []
    reponses = list(nginx or [NGINX_AVEC])

    def executeur(commande, journal, dossier):
        lancees.append(list(commande))
        journal.open("a").write(" ".join(commande) + "\n")
        return 1 if echec and echec in commande else 0

    def lecteur(commande, dossier):
        if commande[:4] == ["terraform", "output", "-no-color", "-raw"]:
            return INVENTAIRE
        if commande[0] == "ansible-inventory":
            return json.dumps({"edge": {"hosts": ["edge-a"]}})
        if commande[0] == "ansible":
            return reponses.pop(0) if len(reponses) > 1 else reponses[0]
        if commande[:2] == ["git", "rev-parse"]:
            return "abc123\n"
        return ""

    r = redeployer.Redeploiement(
        tfvars="codespace.tfvars", secrets=secrets, image_ubuntu=tmp_path / "ubuntu.img",
        cle_ssh=cle, executeur=executeur, lecteur=lecteur, horloge=Horloge(),
        dormir=lambda s: None, **options)
    return r, lancees


def test_trois_etapes_chronometrees_et_dossier_termine(tmp_path, monkeypatch) -> None:
    r, lancees = fabriquer(tmp_path, monkeypatch)
    dossier = r.executer_essai(tmp_path / "runs")
    assert dossier.name == "20261223T210001Z_redeploiement"
    assert (dossier / "TERMINE").exists() and not (dossier / "INVALIDE").exists()
    etapes = json.loads((dossier / "etapes.json").read_text())
    assert [e["nom"] for e in etapes["etapes"]] == ["vm", "site", "premier_segment"]
    for e in etapes["etapes"]:
        assert e["debut"].endswith("Z") and "." in e["debut"] and e["duree_s"] > 0
    assert etapes["total_s"] > 0
    # Destruction avant (non chronométrée), puis création ; site.yml avec les secrets.
    noms = [c[:2] for c in lancees]
    assert noms.index(["terraform", "destroy"]) < noms.index(["terraform", "apply"])
    assert ["ansible-playbook", "-i", "inventaires/terraform.yml", "site.yml", "-e",
            f"@{tmp_path / 'secrets.yml'}"] in lancees
    assert "children" in (tmp_path / "ansible" / "inventaires" / "terraform.yml").read_text()
    assert json.loads((dossier / "version.json").read_text())["commit"] == "abc123"
    assert (dossier / "configuration" / "codespace.tfvars").exists()
    # Aucun secret dans le dossier de l'essai.
    for fichier in dossier.rglob("*"):
        if fichier.is_file():
            assert "ne-doit-pas-sortir" not in fichier.read_text(), fichier


def test_echec_d_une_commande_marque_l_essai_invalide(tmp_path, monkeypatch) -> None:
    r, _ = fabriquer(tmp_path, monkeypatch, echec="site.yml")
    with pytest.raises(redeployer.EchecEtape):
        r.executer_essai(tmp_path / "runs")
    (dossier,) = (tmp_path / "runs").iterdir()
    assert "site.yml" in (dossier / "INVALIDE").read_text()
    assert not (dossier / "TERMINE").exists()
    etapes = json.loads((dossier / "etapes.json").read_text())
    assert [e["nom"] for e in etapes["etapes"]] == ["vm", "site"]
    assert etapes["total_s"] is None


def test_attend_le_premier_segment_accepte(tmp_path, monkeypatch) -> None:
    r, _ = fabriquer(tmp_path, monkeypatch, nginx=[NGINX_SANS, NGINX_SANS, NGINX_AVEC])
    dossier = r.executer_essai(tmp_path / "runs")
    journal = (dossier / "journaux" / "premier_segment.log").read_text()
    assert "premier segment de edge-a accepté" in journal


def test_sans_segment_dans_le_delai(tmp_path, monkeypatch) -> None:
    r, _ = fabriquer(tmp_path, monkeypatch, nginx=[NGINX_SANS], attente_segment_s=10)
    with pytest.raises(redeployer.EchecEtape, match="edge-a"):
        r.executer_essai(tmp_path / "runs")


def test_sans_internet_et_sans_detruire(tmp_path, monkeypatch) -> None:
    r, lancees = fabriquer(tmp_path, monkeypatch, sans_internet=True, detruire=False)
    r.executer_essai(tmp_path / "runs")
    assert not any(c[:2] == ["terraform", "destroy"] for c in lancees)
    apply = next(c for c in lancees if c[:2] == ["terraform", "apply"])
    assert "-var=internet=false" in apply
    # Aucune tolérance : une erreur de cloud-init invalide l'essai, avec ou sans Internet.
    cloud_init = next(c for c in lancees if "ansible.builtin.shell" in c)
    assert cloud_init[-1].endswith("exit 1; }")


def test_le_workflow_vm_execute_le_script() -> None:
    """Le script est exécuté de bout en bout en CI (variante « Trois VM »)."""
    import yaml

    workflow = yaml.safe_load((RACINE / ".github" / "workflows" / "vm.yml").read_text())
    variantes = workflow["jobs"]["vm"]["strategy"]["matrix"]["include"]
    assert sum(1 for v in variantes if v.get("redeployer")) == 1
    texte = (RACINE / ".github" / "workflows" / "vm.yml").read_text()
    assert "python3 deploy/redeployer.py" in texte


def test_machines_fournies_par_inventaire(tmp_path, monkeypatch) -> None:
    """Démo : machines déjà installées, ni Terraform ni destruction ; inventaire copié."""
    r, lancees = fabriquer(tmp_path, monkeypatch)
    inventaire = tmp_path / "demo.yml"
    inventaire.write_text(INVENTAIRE)
    r.tfvars, r.inventaire, r.image_ubuntu, r.cle_ssh = None, inventaire, None, None
    dossier = r.executer_essai(tmp_path / "runs")
    assert not any(c[0] == "terraform" for c in lancees)
    assert all(str(inventaire) in c for c in lancees if c[0] in ("ansible", "ansible-playbook"))
    etapes = json.loads((dossier / "etapes.json").read_text())
    assert [e["nom"] for e in etapes["etapes"]] == ["machines", "site", "premier_segment"]
    assert (dossier / "configuration" / "demo.yml").read_text() == INVENTAIRE
    plan = json.loads((dossier / "plan.json").read_text())
    assert plan["inventaire"] == "demo.yml" and plan["detruire_avant"] is False
    assert (dossier / "TERMINE").exists()


def test_tfvars_demande_l_image_et_la_cle(tmp_path) -> None:
    secrets = tmp_path / "s.yml"
    secrets.write_text("")
    with pytest.raises(SystemExit):
        redeployer.main(["--tfvars", "ci.tfvars", "--secrets", str(secrets)])


def test_readme_redeploiement_verifie_en_ci() -> None:
    """La commande du README (machines fournies) est celle d'une variante de la CI « VM »."""
    import yaml

    readme = (RACINE / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Redéploiement", 1)[1].split("\n## ", 1)[0]
    assert "deploy/preparer_controle.sh" in section
    assert "python3 deploy/redeployer.py --inventaire" in section
    for chemin in ("deploy/preparer_controle.sh", "deploy/ansible/files/pki",
                   "deploy/ansible/inventaires/exemple-4-machines.yml"):
        assert (RACINE / chemin).exists(), chemin
    workflow = yaml.safe_load((RACINE / ".github" / "workflows" / "vm.yml").read_text())
    (job,) = workflow["jobs"].values()
    assert sum(bool(v.get("readme")) for v in job["strategy"]["matrix"]["include"]) == 1
    commandes = " ".join(e.get("run", "") for e in job["steps"])
    assert "deploy/preparer_controle.sh" in commandes
    assert "deploy/redeployer.py --inventaire" in commandes


def test_image_ubuntu_effacee_apres_la_creation_des_vm(tmp_path, monkeypatch) -> None:
    """#256 : Codespace, l'image source n'est plus utile une fois les VM créées."""
    image = tmp_path / "ubuntu.img"
    image.write_text("image")
    r, _ = fabriquer(tmp_path, monkeypatch, effacer_image_ubuntu=True)
    r.executer_essai(tmp_path / "runs")
    assert not image.exists()
    image.write_text("image")
    r, _ = fabriquer(tmp_path, monkeypatch)
    r.executer_essai(tmp_path / "runs2")
    assert image.exists()   # gardée par défaut

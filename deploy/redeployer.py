#!/usr/bin/env python3
"""Redéploiement complet chronométré (S5-4 c3) : VM neuves, site.yml, premier segment reçu.

Deux cibles. Avec ``--tfvars`` (VM de test), il détruit les VM de Terraform (étape non
chronométrée), puis chronomètre trois étapes ; avec ``--inventaire`` (machines fournies pour
la démo, Ubuntu 24.04 joignable par SSH), la première étape est ``machines`` (SSH et sudo) :

1. ``vm`` : création des VM (terraform apply), SSH joignable, cloud-init terminé ;
2. ``site`` : ansible-playbook site.yml (socle, certificats, k3s, images, services) ;
3. ``premier_segment`` : un segment de chaque Edge accepté par Nginx (mTLS) puis le Cloud.

Chaque lancement écrit son dossier dans experiments/runs/ (PROTOCOLE, point 10) : plan,
version du code et images, hôte, fichier de variables, heures UTC à la milliseconde de
chaque étape, sorties des commandes, puis TERMINE, ou INVALIDE avec la raison. Les secrets
ne sont jamais copiés.

Exemple, dans un Codespace préparé (deploy/terraform/README.md) :

    python3 deploy/redeployer.py --tfvars codespace.tfvars --secrets ~/secrets.yml \\
        --image-ubuntu /workspaces/ubuntu.img --cle-ssh ~/.ssh/vidp

Machines fournies (README, section « Redéploiement ») :

    python3 deploy/redeployer.py --inventaire deploy/ansible/inventaires/demo.yml \\
        --secrets deploy/ansible/secrets.yml
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
TERRAFORM = RACINE / "deploy" / "terraform"
ANSIBLE = RACINE / "deploy" / "ansible"
INVENTAIRE = "inventaires/terraform.yml"

# Exécute une commande, sa sortie ajoutée au journal ; renvoie le code de retour.
Executeur = Callable[[Sequence[str], Path, Path], int]
# Exécute une commande et renvoie sa sortie (lecture d'état, non journalisée à part).
Lecteur = Callable[[Sequence[str], Path], str]


class EchecEtape(Exception):
    """Une commande d'une étape a échoué : l'essai est invalide."""


def maintenant() -> datetime:
    return datetime.now(UTC)


def horodatage(instant: datetime) -> str:
    """Heure UTC à la milliseconde (D8)."""
    return instant.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def executer(commande: Sequence[str], journal: Path, dossier: Path) -> int:
    with journal.open("a", encoding="utf-8") as sortie:
        sortie.write(f"$ {shlex.join(commande)}\n")
        sortie.flush()
        # Commandes écrites dans ce script (terraform, ansible), arguments en liste.
        return subprocess.run(commande, cwd=dossier, stdout=sortie,  # noqa: S603
                              stderr=subprocess.STDOUT, check=False).returncode


def lire(commande: Sequence[str], dossier: Path) -> str:
    resultat = subprocess.run(commande, cwd=dossier, capture_output=True,  # noqa: S603
                              text=True, check=False)
    return resultat.stdout


@dataclass
class Redeploiement:
    secrets: Path
    tfvars: str | None = None        # VM de test créées par Terraform
    inventaire: Path | None = None   # ou machines fournies (démo), déjà installées
    image_ubuntu: Path | None = None
    cle_ssh: Path | None = None
    dossier_pool: str | None = None
    sans_internet: bool = False
    detruire: bool = True
    effacer_image_ubuntu: bool = False
    attente_segment_s: int = 900
    pas_segment_s: int = 5
    executeur: Executeur = executer
    lecteur: Lecteur = lire
    horloge: Callable[[], datetime] = maintenant
    dormir: Callable[[float], None] = time.sleep
    etapes: list[dict] = field(default_factory=list)

    def variables_terraform(self) -> list[str]:
        cle_publique = Path(f"{self.cle_ssh}.pub").read_text(encoding="utf-8").strip()
        variables = [f"-var-file={self.tfvars}", f"-var=image_ubuntu={self.image_ubuntu}",
                     f"-var=cle_ssh_publique={cle_publique}"]
        if self.dossier_pool:
            variables.append(f"-var=dossier_pool={self.dossier_pool}")
        if self.sans_internet:
            variables.append("-var=internet=false")
        return variables

    def lancer(self, commande: Sequence[str], journal: Path, dossier: Path) -> None:
        if self.executeur(commande, journal, dossier) != 0:
            raise EchecEtape(f"échec de : {shlex.join(commande)} (voir {journal.name})")

    def ansible(self, *arguments: str) -> list[str]:
        return ["ansible", "-i", self.fichier_inventaire, *arguments]

    @property
    def fichier_inventaire(self) -> str:
        return str(self.inventaire) if self.inventaire else INVENTAIRE

    @property
    def etapes_prevues(self) -> list[str]:
        return ["machines" if self.inventaire else "vm", "site", "premier_segment"]

    def chronometrer(self, nom: str, etape: Callable[[Path], None], journaux: Path) -> None:
        journal = journaux / f"{nom}.log"
        debut = self.horloge()
        entree = {"nom": nom, "debut": horodatage(debut)}
        self.etapes.append(entree)
        try:
            etape(journal)
        finally:
            fin = self.horloge()
            entree["fin"] = horodatage(fin)
            entree["duree_s"] = round((fin - debut).total_seconds(), 3)

    # --- étapes ---------------------------------------------------------------------------

    def preparer(self, journal: Path) -> None:
        """Non chronométré : init de Terraform, destruction des VM existantes."""
        if self.inventaire:
            return   # machines fournies : rien à créer ni à détruire
        self.lancer(["terraform", "init", "-input=false"], journal, TERRAFORM)
        if self.detruire:
            self.lancer(["terraform", "destroy", "-input=false", "-auto-approve",
                         *self.variables_terraform()], journal, TERRAFORM)

    def vm(self, journal: Path) -> None:
        self.lancer(["terraform", "apply", "-input=false", "-auto-approve",
                     *self.variables_terraform()], journal, TERRAFORM)
        # -no-color : sans lui, un terminal en couleur glisse des codes d'échappement dans
        # l'inventaire (T6, 2026-12-29).
        inventaire = self.lecteur(["terraform", "output", "-no-color", "-raw", "inventaire"],
                                  TERRAFORM)
        if "children" not in inventaire:
            raise EchecEtape("terraform output inventaire est vide")
        (ANSIBLE / INVENTAIRE).write_text(inventaire, encoding="utf-8")
        if self.effacer_image_ubuntu and self.image_ubuntu:
            # Copiée dans le dossier des disques : 580 Mo de moins dans un Codespace (#256).
            self.image_ubuntu.unlink(missing_ok=True)
        self.lancer(self.ansible("all", "-m", "ansible.builtin.wait_for_connection",
                                 "-a", "timeout=600"), journal, ANSIBLE)
        # En cas d'erreur de cloud-init, le détail va au journal et l'essai est invalide.
        self.lancer(self.ansible(
            "all", "-m", "ansible.builtin.shell", "-a",
            "cloud-init status --wait || { cloud-init status --long; exit 1; }"),
            journal, ANSIBLE)

    def machines(self, journal: Path) -> None:
        """Machines fournies (démo) : seulement l'accès SSH avec sudo."""
        self.lancer(self.ansible("all", "-m", "ansible.builtin.wait_for_connection",
                                 "-a", "timeout=600"), journal, ANSIBLE)
        self.lancer(self.ansible("all", "-m", "ansible.builtin.command", "-a", "true"),
                    journal, ANSIBLE)

    def site(self, journal: Path) -> None:
        self.lancer(["ansible-playbook", "-i", self.fichier_inventaire, "site.yml",
                     "-e", f"@{self.secrets}"],
                    journal, ANSIBLE)

    def edges(self) -> list[str]:
        sortie = self.lecteur(["ansible-inventory", "-i", self.fichier_inventaire, "--list"],
                              ANSIBLE)
        return sorted(json.loads(sortie).get("edge", {}).get("hosts", []))

    def premier_segment(self, journal: Path) -> None:
        restants = self.edges()
        if not restants:
            raise EchecEtape("aucun Edge dans l'inventaire")
        limite = self.horloge().timestamp() + self.attente_segment_s
        with journal.open("a", encoding="utf-8") as sortie:
            while restants:
                journaux_nginx = self.lecteur(self.ansible(
                    "cloud", "-m", "ansible.builtin.command",
                    "-a", "k3s kubectl -n vidp logs deploy/nginx-mtls"), ANSIBLE)
                for edge in list(restants):
                    if re.search(rf'"PUT /api/v1/segments/{re.escape(edge)}/\S+ HTTP/[\d.]+" 201 ',
                                 journaux_nginx):
                        instant = horodatage(self.horloge())
                        sortie.write(f"{instant} premier segment de {edge} accepté\n")
                        restants.remove(edge)
                if restants and self.horloge().timestamp() > limite:
                    raise EchecEtape(f"aucun segment accepté en {self.attente_segment_s} s pour : "
                                     + ", ".join(restants))
                if restants:
                    self.dormir(self.pas_segment_s)

    # --- dossier de l'essai ---------------------------------------------------------------

    def ecrire(self, dossier: Path, nom: str, contenu: object) -> None:
        (dossier / nom).write_text(json.dumps(contenu, indent=2, ensure_ascii=False) + "\n",
                                   encoding="utf-8")

    def decrire(self, dossier: Path) -> None:
        self.ecrire(dossier, "plan.json", {
            "type": "redeploiement", "tfvars": self.tfvars,
            "inventaire": self.inventaire.name if self.inventaire else None,
            "sans_internet": self.sans_internet,
            "detruire_avant": self.detruire and not self.inventaire,
            "attente_segment_s": self.attente_segment_s,
            "etapes_chronometrees": self.etapes_prevues})
        images = ANSIBLE / "images.json"
        self.ecrire(dossier, "version.json", {
            "commit": self.lecteur(["git", "rev-parse", "HEAD"], RACINE).strip(),
            "arbre_modifie": bool(self.lecteur(["git", "status", "--porcelain"], RACINE).strip()),
            "images": json.loads(images.read_text(encoding="utf-8")) if images.exists() else None})
        epinglage = TERRAFORM / "epinglage.auto.tfvars.json"
        lscpu = self.lecteur(["lscpu", "-J"], RACINE)
        self.ecrire(dossier, "session.json", {
            "lscpu_hote": json.loads(lscpu) if lscpu.strip() else None,
            "epinglage": (json.loads(epinglage.read_text(encoding="utf-8"))
                          if epinglage.exists() else {})})
        configuration = dossier / "configuration"
        configuration.mkdir()
        # Fichier de variables ou inventaire : adresses et tailles, aucun secret.
        source = self.inventaire if self.inventaire else TERRAFORM / str(self.tfvars)
        (configuration / source.name).write_text(source.read_text(encoding="utf-8"),
                                                 encoding="utf-8")

    def executer_essai(self, sortie: Path) -> Path:
        debut = self.horloge()
        dossier = sortie / f"{debut.strftime('%Y%m%dT%H%M%SZ')}_redeploiement"
        journaux = dossier / "journaux"
        journaux.mkdir(parents=True)
        self.decrire(dossier)
        try:
            self.preparer(journaux / "preparation.log")
            if self.inventaire:
                self.chronometrer("machines", self.machines, journaux)
            else:
                self.chronometrer("vm", self.vm, journaux)
            self.chronometrer("site", self.site, journaux)
            self.chronometrer("premier_segment", self.premier_segment, journaux)
        except (EchecEtape, OSError, ValueError) as erreur:
            self.ecrire(dossier, "etapes.json", self.resume())
            (dossier / "INVALIDE").write_text(f"{erreur}\n", encoding="utf-8")
            raise
        self.ecrire(dossier, "etapes.json", self.resume())
        (dossier / "TERMINE").write_text(f"{horodatage(self.horloge())}\n", encoding="utf-8")
        return dossier

    def resume(self) -> dict:
        terminees = [e for e in self.etapes if "fin" in e]
        total = None
        if len(terminees) == 3 and terminees == self.etapes:
            debut = datetime.fromisoformat(self.etapes[0]["debut"].replace("Z", "+00:00"))
            fin = datetime.fromisoformat(self.etapes[-1]["fin"].replace("Z", "+00:00"))
            total = round((fin - debut).total_seconds(), 3)
        return {"etapes": self.etapes, "total_s": total}


def main(arguments: Sequence[str] | None = None) -> int:
    analyse = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    cible = analyse.add_mutually_exclusive_group(required=True)
    cible.add_argument("--tfvars",
                       help="VM de test : fichier de deploy/terraform, ex. codespace.tfvars")
    cible.add_argument("--inventaire", type=Path,
                       help="machines fournies (démo) : inventaire Ansible, déjà rempli")
    analyse.add_argument("--secrets", type=Path, required=True,
                         help="fichier de secrets d'Ansible (Vault) ; jamais copié")
    analyse.add_argument("--image-ubuntu", type=Path, help="avec --tfvars")
    analyse.add_argument("--cle-ssh", type=Path,
                         help="avec --tfvars : clé privée, la .pub va aux VM")
    analyse.add_argument("--dossier-pool")
    analyse.add_argument("--sans-internet", action="store_true",
                         help="VM sur un réseau isolé, sans NAT ni DNS (D12)")
    analyse.add_argument("--sans-detruire", action="store_true",
                         help="ne pas détruire les VM avant")
    analyse.add_argument("--effacer-image-ubuntu", action="store_true",
                         help="avec --tfvars : effacer l'image Ubuntu source une fois les VM"
                              " créées (Codespace, #256)")
    analyse.add_argument("--sortie", type=Path, default=RACINE / "experiments" / "runs")
    options = analyse.parse_args(arguments)
    if options.tfvars and not (options.image_ubuntu and options.cle_ssh):
        analyse.error("--tfvars demande --image-ubuntu et --cle-ssh")
    redeploiement = Redeploiement(
        secrets=options.secrets.resolve(), tfvars=options.tfvars,
        inventaire=options.inventaire.resolve() if options.inventaire else None,
        image_ubuntu=options.image_ubuntu.resolve() if options.image_ubuntu else None,
        cle_ssh=options.cle_ssh.resolve() if options.cle_ssh else None,
        dossier_pool=options.dossier_pool, sans_internet=options.sans_internet,
        detruire=not options.sans_detruire, effacer_image_ubuntu=options.effacer_image_ubuntu)
    try:
        dossier = redeploiement.executer_essai(options.sortie)
    except (EchecEtape, OSError, ValueError) as erreur:
        print(f"redéploiement invalide : {erreur}", file=sys.stderr)
        return 1
    print(json.dumps({"dossier": str(dossier), **redeploiement.resume()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

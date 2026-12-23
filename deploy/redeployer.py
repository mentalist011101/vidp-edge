#!/usr/bin/env python3
"""Redéploiement complet chronométré (S5-4 c3) : VM neuves, site.yml, premier segment reçu.

Détruit les VM de Terraform (étape non chronométrée), puis chronomètre trois étapes :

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
    tfvars: str
    secrets: Path
    image_ubuntu: Path
    cle_ssh: Path
    dossier_pool: str | None = None
    sans_internet: bool = False
    detruire: bool = True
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
        return ["ansible", "-i", INVENTAIRE, *arguments]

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
        self.lancer(["terraform", "init", "-input=false"], journal, TERRAFORM)
        if self.detruire:
            self.lancer(["terraform", "destroy", "-input=false", "-auto-approve",
                         *self.variables_terraform()], journal, TERRAFORM)

    def vm(self, journal: Path) -> None:
        self.lancer(["terraform", "apply", "-input=false", "-auto-approve",
                     *self.variables_terraform()], journal, TERRAFORM)
        inventaire = self.lecteur(["terraform", "output", "-raw", "inventaire"], TERRAFORM)
        if "children" not in inventaire:
            raise EchecEtape("terraform output inventaire est vide")
        (ANSIBLE / INVENTAIRE).write_text(inventaire, encoding="utf-8")
        self.lancer(self.ansible("all", "-m", "ansible.builtin.wait_for_connection",
                                 "-a", "timeout=600"), journal, ANSIBLE)
        # Sans Internet, un module de cloud-init qui cherche le réseau finit en erreur : on
        # garde le détail dans le journal et on n'accepte que si le premier démarrage est fini.
        fini = "test -f /var/lib/cloud/instance/boot-finished"
        tolerance = fini if self.sans_internet else "false"
        self.lancer(self.ansible(
            "all", "-m", "ansible.builtin.shell", "-a",
            f"cloud-init status --wait || {{ cloud-init status --long; {tolerance}; }}"),
            journal, ANSIBLE)

    def site(self, journal: Path) -> None:
        self.lancer(["ansible-playbook", "-i", INVENTAIRE, "site.yml", "-e", f"@{self.secrets}"],
                    journal, ANSIBLE)

    def edges(self) -> list[str]:
        sortie = self.lecteur(["ansible-inventory", "-i", INVENTAIRE, "--list"], ANSIBLE)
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
            "type": "redeploiement", "tfvars": self.tfvars, "sans_internet": self.sans_internet,
            "detruire_avant": self.detruire, "attente_segment_s": self.attente_segment_s,
            "etapes_chronometrees": ["vm", "site", "premier_segment"]})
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
        (configuration / Path(self.tfvars).name).write_text(
            (TERRAFORM / self.tfvars).read_text(encoding="utf-8"), encoding="utf-8")

    def executer_essai(self, sortie: Path) -> Path:
        debut = self.horloge()
        dossier = sortie / f"{debut.strftime('%Y%m%dT%H%M%SZ')}_redeploiement"
        journaux = dossier / "journaux"
        journaux.mkdir(parents=True)
        self.decrire(dossier)
        try:
            self.preparer(journaux / "preparation.log")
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
    analyse.add_argument("--tfvars", required=True,
                         help="fichier de deploy/terraform, ex. codespace.tfvars")
    analyse.add_argument("--secrets", type=Path, required=True,
                         help="fichier de secrets d'Ansible (Vault) ; jamais copié")
    analyse.add_argument("--image-ubuntu", type=Path, required=True)
    analyse.add_argument("--cle-ssh", type=Path, required=True,
                         help="clé privée ; la .pub va aux VM")
    analyse.add_argument("--dossier-pool")
    analyse.add_argument("--sans-internet", action="store_true",
                         help="VM sans route par défaut (D12)")
    analyse.add_argument("--sans-detruire", action="store_true",
                         help="ne pas détruire les VM avant")
    analyse.add_argument("--sortie", type=Path, default=RACINE / "experiments" / "runs")
    options = analyse.parse_args(arguments)
    redeploiement = Redeploiement(
        tfvars=options.tfvars, secrets=options.secrets.resolve(),
        image_ubuntu=options.image_ubuntu.resolve(), cle_ssh=options.cle_ssh.resolve(),
        dossier_pool=options.dossier_pool, sans_internet=options.sans_internet,
        detruire=not options.sans_detruire)
    try:
        dossier = redeploiement.executer_essai(options.sortie)
    except (EchecEtape, OSError, ValueError) as erreur:
        print(f"redéploiement invalide : {erreur}", file=sys.stderr)
        return 1
    print(json.dumps({"dossier": str(dossier), **redeploiement.resume()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

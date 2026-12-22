"""Journaux vers Loki (S4-3, D8) : Fluent Bit et Loki réels, avec la configuration du dépôt.

Critère de S4-3 : on retrouve les journaux d'un événement par son identifiant. On vérifie aussi
le buffer disque de Fluent Bit : une ligne écrite pendant que Loki est injoignable arrive quand
il revient, avec sa date d'écriture.

Les journaux viennent du vrai formateur des services (common/logs.py), écrits comme le pilote
json-file de Docker les écrit, dans un dossier monté à la place de /var/lib/docker/containers.
Ce n'est pas une mesure : rien n'est chronométré.

    VIDP_E2E=1 uv run pytest tests/e2e/test_journaux.py -v
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from common.ids import EventId
from common.logs import JsonFormatter

RACINE = Path(__file__).resolve().parents[2]
OBS = RACINE / "observability"
LOKI = "grafana/loki:3.5.0"
FLUENT_BIT = "fluent/fluent-bit:4.0.3"
DELAI_S = 90.0

pytestmark = pytest.mark.skipif(
    os.environ.get("VIDP_E2E") != "1" or shutil.which("docker") is None,
    reason="VIDP_E2E=1 et Docker requis")


def docker(*args: str, verifier: bool = True) -> str:
    sortie = subprocess.run(["docker", *args], capture_output=True, text=True,  # noqa: S603, S607
                            check=False)
    if verifier and sortie.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)} : {sortie.stderr.strip()}")
    return sortie.stdout.strip()


class Pile:
    """Loki et Fluent Bit sur un réseau Docker à eux ; journaux factices dans `conteneurs`."""

    def __init__(self, dossier: Path) -> None:
        self.nom = f"vidp-journaux-{uuid.uuid4().hex[:8]}"
        self.conteneurs = dossier / "conteneurs" / "abc"
        self.conteneurs.mkdir(parents=True)
        self.fichier = self.conteneurs / "abc-json.log"
        self.fichier.touch()
        self.loki_donnees = dossier / "loki"
        self.stockage = dossier / "fluent-bit"
        for d in (self.loki_donnees, self.stockage):
            d.mkdir()
            d.chmod(0o777)  # Loki tourne sous l'utilisateur 10001
        self.url = ""

    def demarrer_loki(self) -> None:
        docker("run", "-d", "--name", f"{self.nom}-loki", "--network", self.nom,
               "--network-alias", "loki", "-p", "127.0.0.1::3100",
               "-v", f"{OBS / 'loki' / 'loki.yml'}:/etc/loki/loki.yml:ro",
               "-v", f"{self.loki_donnees}:/loki", LOKI, "-config.file=/etc/loki/loki.yml")
        port = docker("port", f"{self.nom}-loki", "3100/tcp").splitlines()[0].rsplit(":", 1)[1]
        self.url = f"http://127.0.0.1:{port}"
        attendre(lambda: self.pret(), "Loki prêt")

    def pret(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "/ready", timeout=3) as r:  # noqa: S310
                return r.status == 200
        except OSError:
            return False

    def demarrer(self) -> None:
        docker("network", "create", self.nom)
        self.demarrer_loki()
        docker("run", "-d", "--name", f"{self.nom}-fluent-bit", "--network", self.nom,
               "-e", "LOKI_HOTE=loki",
               "-v", f"{OBS / 'fluent-bit'}:/fluent-bit/etc:ro",
               "-v", f"{self.conteneurs.parent}:/var/lib/docker/containers:ro",
               "-v", f"{self.stockage}:/var/fluent-bit/stockage", FLUENT_BIT)

    def arreter(self) -> None:
        for suffixe in ("fluent-bit", "loki"):
            docker("rm", "-f", f"{self.nom}-{suffixe}", verifier=False)
        docker("network", "rm", self.nom, verifier=False)

    def ecrire(self, service: str, host: str | None, msg: str, **extra: object) -> None:
        """Une ligne du formateur des services, enveloppée comme par le pilote json-file."""
        record = logging.makeLogRecord({"name": f"{service}.test", "levelname": "INFO",
                                        "levelno": logging.INFO, "msg": msg, **extra})
        ligne = JsonFormatter(service, host).format(record)
        horodatage = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
        with self.fichier.open("a") as f:
            f.write(json.dumps({"log": ligne + "\n", "stream": "stdout",
                                "time": horodatage}) + "\n")

    def libelles(self) -> list[str]:
        """Noms des libellés stockés par Loki (index des flux)."""
        with urllib.request.urlopen(f"{self.url}/loki/api/v1/labels", timeout=5) as r:  # noqa: S310
            return json.load(r)["data"]

    def chercher(self, requete: str) -> list[dict]:
        """Lignes rendues par Loki pour une requête LogQL, sur la dernière heure."""
        maintenant = time.time_ns()
        parametres = urllib.parse.urlencode({
            "query": requete, "start": maintenant - 3600 * 10**9, "end": maintenant + 10**9,
            "limit": 1000})
        try:
            with urllib.request.urlopen(  # noqa: S310
                    f"{self.url}/loki/api/v1/query_range?{parametres}", timeout=5) as r:
                donnees = json.load(r)
        except OSError:
            return []
        return [{"labels": flux["stream"], **json.loads(ligne)}
                for flux in donnees["data"]["result"] for _, ligne in flux["values"]]


def attendre(condition, quoi: str) -> None:
    limite = time.monotonic() + DELAI_S
    while not condition():
        if time.monotonic() > limite:
            raise AssertionError(f"délai dépassé : {quoi}")
        time.sleep(1)


@pytest.fixture
def pile(tmp_path: Path) -> Iterator[Pile]:
    p = Pile(tmp_path)
    try:
        p.demarrer()
        yield p
    finally:
        if os.environ.get("VIDP_E2E_GARDER") != "1":
            p.arreter()


def test_journaux_d_un_evenement_retrouves_par_son_identifiant(pile: Pile) -> None:
    seg = EventId("edge-a", "cam1-20261222-150000", 7, "480p")
    autre = EventId("edge-a", "cam1-20261222-150000", 8, "480p")
    pile.ecrire("edge", "edge-a", "segment publié", **seg.log_fields())
    pile.ecrire("edge", "edge-a", "élément confirmé", http=201, **seg.log_fields())
    pile.ecrire("edge", "edge-a", "élément confirmé", http=201, **autre.log_fields())
    pile.ecrire("cloud", "cloud", "segment reçu", **seg.log_fields())
    pile.ecrire("edge", "edge-a", "envoyeur démarré")  # sans événement
    # Ligne qui n'est pas de nos services (PostgreSQL, par exemple) : jamais envoyée.
    with pile.fichier.open("a") as f:
        f.write(json.dumps({"log": "LOG:  checkpoint starting\n", "stream": "stderr",
                            "time": "2026-12-22T15:00:00.000000Z"}) + "\n")

    requete = f'{{job="vidp"}} | json | event="{seg.key()}"'
    attendre(lambda: len(pile.chercher(requete)) == 3, "les 3 journaux de l'événement")
    lignes = pile.chercher(requete)
    assert sorted(ligne["msg"] for ligne in lignes) == \
        ["segment publié", "segment reçu", "élément confirmé"]
    assert {(ligne["labels"]["service"], ligne["labels"]["node"]) for ligne in lignes} == \
        {("edge", "edge-a"), ("cloud", "cloud")}
    assert all(ligne["ts"].endswith("Z") and ligne["segment"] == 7 for ligne in lignes)
    # Libellés stockés bornés : l'identifiant de l'événement n'en est pas un (`| json` l'ajoute
    # seulement au résultat de la requête). Loki 3 ajoute de lui-même `service_name`.
    assert set(pile.libelles()) <= {"job", "service", "node", "level", "service_name"}
    attendre(lambda: len(pile.chercher('{job="vidp"}')) == 5, "les 5 lignes de nos services")


def test_coupure_de_loki_rien_n_est_perdu(pile: Pile) -> None:
    """Buffer disque de Fluent Bit : écrit pendant la coupure, envoyé au retour de Loki."""
    avant = EventId("edge-b", "cam2-20261222-150000", 1, "360p")
    pendant = EventId("edge-b", "cam2-20261222-150000", 2, "360p")
    pile.ecrire("edge", "edge-b", "élément confirmé", **avant.log_fields())
    attendre(lambda: pile.chercher(f'{{node="edge-b"}} | json | event="{avant.key()}"'),
             "journal écrit avant la coupure")

    docker("stop", f"{pile.nom}-loki")
    pile.ecrire("edge", "edge-b", "cloud injoignable, envois suspendus", **pendant.log_fields())
    ecrit = time.time()
    time.sleep(10)  # Fluent Bit lit la ligne et échoue à l'envoyer : elle reste sur son disque
    docker("start", f"{pile.nom}-loki")
    port = docker("port", f"{pile.nom}-loki", "3100/tcp").splitlines()[0].rsplit(":", 1)[1]
    pile.url = f"http://127.0.0.1:{port}"

    requete = f'{{node="edge-b"}} | json | event="{pendant.key()}"'
    attendre(lambda: pile.chercher(requete), "journal écrit pendant la coupure, après le retour")
    [ligne] = pile.chercher(requete)
    instant = datetime.fromisoformat(ligne["ts"].replace("Z", "+00:00")).timestamp()
    assert abs(instant - ecrit) < 5, "la ligne garde sa date d'écriture, pas celle de l'envoi"

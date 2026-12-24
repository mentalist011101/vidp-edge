"""Déroulé du test de charge (T5) : ordre des paires, pod de l'injecteur, essai et campagne,
sans machine."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from experiments.charge import lancer as ch
from experiments.essai.lancer import Horloge
from experiments.essai.pilote import TABLES

DEPLOIEMENT = {"spec": {"template": {"spec": {
    "nodeSelector": {"kubernetes.io/hostname": "edge-a"},
    "hostAliases": [{"ip": "10.0.0.20", "hostnames": ["cloud"]}],
    "securityContext": {"fsGroup": 10001},
    "containers": [
        {"name": "camera", "image": "mediamtx"},
        {"name": "edge", "image": "ghcr.io/x/edge@sha256:abc",
         "securityContext": {"runAsUser": 10001, "readOnlyRootFilesystem": True},
         "env": [{"name": "EDGE_NODE_ID", "value": "edge-a"},
                 {"name": "EDGE_CLOUD_URL", "value": "https://cloud:8443"},
                 {"name": "EDGE_TLS_CA", "value": "/etc/vidp/pki/ca.crt"},
                 {"name": "EDGE_TLS_CERT", "value": "/etc/vidp/pki/edge-a.crt"},
                 {"name": "EDGE_TLS_CLE", "value": "/etc/vidp/pki/edge-a.key"}]}],
    "volumes": [{"name": "pki", "hostPath": {"path": "/etc/vidp/pki", "type": "Directory"}},
                {"name": "buffer", "persistentVolumeClaim": {"claimName": "edge-a-buffer"}}],
}}}}


def test_l_ordre_tire_redonne_le_tableau_du_protocole():
    assert ch.ordre() == {1: ["2F", "1F"], 2: ["2F", "1F"], 3: ["2F", "1F"],
                          4: ["1F", "2F"], 5: ["2F", "1F"]}
    essais = ch.campagne()
    assert len(essais) == 10
    assert [(e.configuration, e.paire, e.rang) for e in essais[6:8]] == [
        ("1F", 4, 1), ("2F", 4, 2)]
    assert essais[0].flux == ("C1", "C6") and essais[1].flux == ("C1",)
    assert ch.campagne(0.1)[0].phases_s == {"chauffe": 30.0, "charge": 120.0, "vol": 30.0}


def test_pod_de_l_injecteur_reprend_image_reseau_et_certificat_de_l_edge():
    essai = ch.Essai("2F", 3, 1)
    pod = ch.pod_injecteur(DEPLOIEMENT, essai, "/var/lib/vidp/charge/runs/x", "charge-x")
    spec = pod["spec"]
    c = spec["containers"][0]
    assert c["image"] == "ghcr.io/x/edge@sha256:abc"
    assert c["securityContext"]["readOnlyRootFilesystem"] is True
    assert spec["nodeSelector"] == {"kubernetes.io/hostname": "edge-a"}
    assert spec["hostAliases"][0]["hostnames"] == ["cloud"]
    assert spec["restartPolicy"] == "Never"
    cmd = c["command"]
    assert cmd[cmd.index("--cloud-url") + 1] == "https://cloud:8443"
    assert cmd[cmd.index("--duree") + 1] == "1500" and cmd[cmd.index("--vol") + 1] == "300"
    assert [cmd[i + 1] for i, a in enumerate(cmd) if a == "--flux"] == [
        "C1=/charge/corpus/C1", "C6=/charge/corpus/C6"]
    assert cmd[cmd.index("--tls-cle") + 1] == "/etc/vidp/pki/edge-a.key"
    volumes = {v["name"]: v for v in spec["volumes"]}
    assert volumes["pki"]["hostPath"]["path"] == "/etc/vidp/pki"
    assert volumes["sortie"]["hostPath"]["path"] == "/var/lib/vidp/charge/runs/x"
    assert "buffer" not in volumes  # le buffer de l'Edge n'est pas touché
    assert ch.utilisateur(DEPLOIEMENT) == 10001
    assert set(ch.configmap_code()["data"]) == {"injecteur.py", "corpus.py"}


class FausseHorloge(Horloge):
    def __init__(self, t: float = 1_800_000_000.0) -> None:
        self.t = t
        super().__init__(maintenant=lambda: self.t, dormir=self._dormir)

    def _dormir(self, s: float) -> None:
        self.t += s


class FausseMachines:
    """Répond aux appels de `lancer` comme un déploiement où l'injecteur a fini."""

    def __init__(self, resume: dict | None, phase: str = "Succeeded") -> None:
        self.resume, self.phase = resume, phase
        self.kubectl_appels: list[tuple] = []
        self.commandes: list[str] = []
        self.arrete = False

    def kubectl(self, *args, entree=None, delai_s=600):
        self.kubectl_appels.append((args, entree))
        if args[:2] == ("get", "pod"):
            return self.phase
        return "journal du pod" if args[0] == "logs" else ""

    def sur(self, machine, commande, entree=None, delai_s=600):
        self.commandes.append(commande)
        if commande.endswith("injecteur.json"):
            if self.resume is None:
                raise RuntimeError("absent")
            return json.dumps(self.resume).encode()
        if commande.endswith("injecteur.jsonl"):
            return b'{"cle": "edge-a/v/0/360p"}\n'
        if commande.endswith("injecteur.csv"):
            return b"cle,flux,variante,prevu,debut,fin,statut\n"
        if commande.endswith("corpus.json"):
            return b'{"empreinte": "e"}'
        return b""

    def deploiement(self, nom):
        return DEPLOIEMENT

    def arreter_edges(self):
        self.arrete = True


class FauxPilote:
    nom = "k3s"
    edges = ("edge-a",)

    def __init__(self) -> None:
        self.remises: list[dict] = []

    def remise_a_zero(self, variables):
        self.remises.append(variables)

    def sql_csv(self, requete):
        return "id\n1\n"

    def configuration(self):
        return {"cloud/cloud": []}

    def machines(self):
        return {"cloud": {"vcpu": 2}}

    @contextmanager
    def observation(self):
        raise RuntimeError("tunnel impossible")
        yield  # pragma: no cover


def _resume(invalide=()):
    return {"t0": "2027-01-15T08:00:05.000Z", "fin": "2027-01-15T08:30:00.000Z",
            "invalide": list(invalide)}


def test_un_essai_ecrit_son_dossier_et_termine(tmp_path):
    m, pilote = FausseMachines(_resume()), FauxPilote()
    d = ch.lancer(ch.Essai("2F", 1, 1), pilote, tmp_path, horloge=FausseHorloge(), machines=m)

    assert d.name.endswith("_charge-2F_p1")
    assert pilote.remises == [ch.plan.MODES["EF"]] and m.arrete
    pods = [json.loads(e) for a, e in m.kubectl_appels if a[:2] == ("apply", "-f")]
    assert [p["kind"] for p in pods] == ["ConfigMap", "Pod"]
    assert "sudo install -d -o 10001" in m.commandes[0]
    assert json.loads((d / "plan.json").read_text())["flux"] == ["C1", "C6"]
    assert (d / "injecteur" / "injecteur.jsonl").exists()
    assert (d / "injecteur.csv").read_text().startswith("cle,flux,variante,prevu,debut,fin,")
    assert sorted(p.name for p in (d / "corpus").iterdir()) == ["C1.json", "C6.json"]
    assert {p.stem for p in (d / "cloud").iterdir()} == set(TABLES)
    phases = json.loads((d / "phases.json").read_text())["phases"]
    assert phases["chauffe"][0] == "2027-01-15T08:00:05.000Z"
    assert phases["charge"] == ["2027-01-15T08:05:05.000Z", "2027-01-15T08:25:05.000Z"]
    # Observation injoignable : l'essai est invalide, mais son dossier est complet.
    assert "accès à l'observation" in (d / "INVALIDE").read_text()
    assert (d / "TERMINE").exists()


def test_retard_de_l_injecteur_ou_pod_en_echec_rendent_invalide(tmp_path):
    m = FausseMachines(_resume(["2 envoi(s) partis plus de 1 s après leur heure"]),
                       phase="Failed")
    d = ch.lancer(ch.Essai("1F", 2, 2), FauxPilote(), tmp_path, horloge=FausseHorloge(),
                  machines=m)
    texte = (d / "INVALIDE").read_text()
    assert "pod Failed" in texte and "partis plus de 1 s" in texte


def test_sans_resume_l_essai_est_invalide(tmp_path):
    d = ch.lancer(ch.Essai("1F", 2, 2), FauxPilote(), tmp_path, horloge=FausseHorloge(),
                  machines=FausseMachines(None))
    assert "injecteur.json absent" in (d / "INVALIDE").read_text()
    assert (d / "TERMINE").exists()


def _dossier(runs: Path, nom: str, invalide: bool = False) -> Path:
    d = runs / nom
    d.mkdir(parents=True)
    if invalide:
        (d / "INVALIDE").write_text("x")
    (d / "TERMINE").write_text("t")
    return d


def test_campagne_reprend_et_relance_les_invalides_apres_leur_paire(tmp_path):
    _dossier(tmp_path, "20270115T080000Z_charge-2F_p1")
    _dossier(tmp_path, "20270115T090000Z_charge-1F_p1", invalide=True)
    assert ch.faits(tmp_path) == {("2F", 1)}
    lances, n = [], iter(range(100))
    invalides = {("1F", 2)}  # invalide une fois, puis valide

    def lancer_un(e):
        lances.append((e.configuration, e.paire))
        mauvais = (e.configuration, e.paire) in invalides
        invalides.discard((e.configuration, e.paire))
        return _dossier(tmp_path, f"x{next(n)}_charge-{e.configuration}_p{e.paire}", mauvais)

    ch.executer_campagne(FauxPilote(), tmp_path, lancer_un=lancer_un)
    assert lances[:5] == [("1F", 1), ("2F", 2), ("1F", 2), ("1F", 2), ("2F", 3)]
    assert len(lances) == 10


def test_campagne_s_arrete_sur_un_essai_deux_fois_invalide(tmp_path):
    n = iter(range(100))

    def lancer_un(e):
        return _dossier(tmp_path, f"x{next(n)}_charge-{e.configuration}_p{e.paire}", True)

    with pytest.raises(RuntimeError, match="invalide deux fois"):
        ch.executer_campagne(FauxPilote(), tmp_path, lancer_un=lancer_un)

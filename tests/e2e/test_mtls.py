"""Entrée mTLS du Cloud (S5-1, D9) : vrai Nginx avec la configuration du dépôt.

Critère de S5-1 : un faux Edge est refusé. Nginx est lancé dans Docker avec
deploy/nginx/mtls.conf.template et une PKI fraîche (deploy/pki/pki.sh) ; derrière lui, le faux
Cloud des tests de l'envoyeur, sur la machine hôte. On envoie avec le vrai envoyeur de l'Edge.
Ce n'est pas une mesure : rien n'est chronométré.

    VIDP_E2E=1 uv run pytest tests/e2e/test_mtls.py -v
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import ssl
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from edge.envoyeur import ConfigEnvoyeur, Envoyeur
from tests.outils_envoi import NODE, VIDEO, FauxCloud, chemin, deposer_tout, faux_cloud

RACINE = Path(__file__).resolve().parents[2]
PKI = RACINE / "deploy" / "pki" / "pki.sh"
NGINX = "nginx:1.29-alpine"

pytestmark = pytest.mark.skipif(
    os.environ.get("VIDP_E2E") != "1" or shutil.which("docker") is None
    or shutil.which("openssl") is None, reason="VIDP_E2E=1, Docker et openssl requis")


def docker(*args: str, verifier: bool = True) -> str:
    sortie = subprocess.run(["docker", *args], capture_output=True, text=True,  # noqa: S603, S607
                            check=False)
    if verifier and sortie.returncode != 0:
        raise AssertionError(f"docker {' '.join(args)} : {sortie.stderr.strip()}")
    return sortie.stdout.strip()


def pki(*args: str | Path) -> None:
    subprocess.run([str(PKI), *map(str, args)], check=True, capture_output=True)  # noqa: S603


class Entree:
    """Nginx mTLS devant le faux Cloud ; `port` est l'entrée publiée sur 127.0.0.1."""

    def __init__(self, dossier: Path, etat: FauxCloud, port_cloud: int) -> None:
        self.pki = dossier / "pki"
        pki("ca", self.pki)
        pki("serveur", self.pki, "cloud", "DNS:cloud", "IP:127.0.0.1")
        for noeud in (NODE, "edge-b"):
            pki("client", self.pki, noeud)
        pki("crl", self.pki)  # Nginx exige la liste de révocation (ssl_crl, #178)
        self.autre = dossier / "autre-ca"
        pki("ca", self.autre)
        pki("client", self.autre, NODE)
        # L'image nginx lit les fichiers sous son propre utilisateur : clés lisibles pour le test.
        for cle in self.pki.glob("*.key"):
            cle.chmod(0o644)
        self.etat = etat
        self.nom = f"vidp-mtls-{uuid.uuid4().hex[:8]}"
        docker("run", "-d", "--name", self.nom, "--add-host", "hote:host-gateway",
               "-e", f"CLOUD_AMONT=hote:{port_cloud}", "-p", "127.0.0.1::8443",
               "-v", f"{RACINE / 'deploy' / 'nginx' / 'mtls.conf.template'}:"
                     "/etc/nginx/templates/mtls.conf.template:ro",
               "-v", f"{self.pki}:/etc/nginx/pki:ro", NGINX)
        self.port = int(docker("port", self.nom, "8443/tcp").splitlines()[0].rsplit(":", 1)[1])
        self.attendre()

    def contexte(self, cert: Path | None = None, cle: Path | None = None) -> ssl.SSLContext:
        ctx = ssl.create_default_context(cafile=self.pki / "ca.crt")
        if cert:
            ctx.load_cert_chain(cert, cle)
        return ctx

    def requete(self, methode: str, chemin_: str, ctx: ssl.SSLContext,
                corps: bytes = b"") -> tuple[int, bytes]:
        c = http.client.HTTPSConnection("127.0.0.1", self.port, context=ctx, timeout=5)
        try:
            c.request(methode, chemin_, body=corps)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def attendre(self) -> None:
        limite = time.monotonic() + 30
        ctx = self.contexte(self.pki / f"{NODE}.crt", self.pki / f"{NODE}.key")
        while True:
            try:
                self.requete("GET", "/", ctx)
                return
            except OSError:
                if time.monotonic() > limite:
                    raise AssertionError(docker("logs", self.nom, verifier=False)) from None
                time.sleep(0.5)

    def recharger(self) -> None:
        """Nginx relit crl.pem (ssl_crl) : à faire après une révocation."""
        for cle in self.pki.glob("*.key"):
            cle.chmod(0o644)
        docker("exec", self.nom, "nginx", "-s", "reload")

    def arreter(self) -> None:
        docker("rm", "-f", self.nom, verifier=False)


@pytest.fixture
def entree(tmp_path: Path) -> Iterator[Entree]:
    with faux_cloud(hote="0.0.0.0") as (etat, url):  # noqa: S104 (joignable depuis le conteneur)
        etat.panne_tous_les = 0
        e = Entree(tmp_path, etat, int(url.rsplit(":", 1)[1]))
        try:
            yield e
        finally:
            if os.environ.get("VIDP_E2E_GARDER") != "1":
                e.arreter()


def envoyeur(racine: Path, entree: Entree, cert: Path, cle: Path) -> Envoyeur:
    return Envoyeur(ConfigEnvoyeur(
        racine=racine, cloud_url=f"https://127.0.0.1:{entree.port}", delai_requete_s=5.0,
        lien_base_s=0.0, alea=0.0, essai_base_s=0.0, tls_ca=entree.pki / "ca.crt",
        tls_cert=cert, tls_cle=cle))


def test_edge_legitime_envoie_tout_par_nginx(entree: Entree, tmp_path: Path) -> None:
    tous = deposer_tout(tmp_path / "buffer", segments=2, blocs=1)
    e = envoyeur(tmp_path / "buffer", entree, entree.pki / f"{NODE}.crt",
                 entree.pki / f"{NODE}.key")
    for _ in range(20):
        e.passe()
        if not e.a_envoyer():
            break
    assert {chemin(d) for d in tous} <= set(entree.etat.recus)
    assert sum(e.buffer.pertes().values()) == 0


def test_faux_edge_avec_le_certificat_d_un_autre_noeud(entree: Entree, tmp_path: Path) -> None:
    """edge-b, certificat valide, envoie au nom d'edge-a : 403, rien n'arrive au Cloud."""
    tous = deposer_tout(tmp_path / "buffer", segments=1, blocs=0)
    e = envoyeur(tmp_path / "buffer", entree, entree.pki / "edge-b.crt",
                 entree.pki / "edge-b.key")
    for _ in range(3):
        e.passe()
    assert not entree.etat.recus and not entree.etat.journal
    # 403 est un refus définitif : compté comme perte « refuse », rien n'est jeté (D4).
    assert e.buffer.pertes()["refuse"] >= 1
    assert len(list((tmp_path / "buffer" / "a-envoyer").glob("*.json"))) == len(tous)
    code, corps = entree.requete(
        "PUT", f"/api/v1/videos/{NODE}/{VIDEO}",
        entree.contexte(entree.pki / "edge-b.crt", entree.pki / "edge-b.key"), b"{}")
    assert code == 403 and json.loads(corps)["erreur"] == "noeud_certificat"


@pytest.mark.parametrize("cas", ["sans_certificat", "autre_ca"])
def test_faux_edge_sans_certificat_valide(entree: Entree, cas: str) -> None:
    ctx = (entree.contexte() if cas == "sans_certificat" else
           entree.contexte(entree.autre / f"{NODE}.crt", entree.autre / f"{NODE}.key"))
    try:
        code, _ = entree.requete("PUT", f"/api/v1/videos/{NODE}/{VIDEO}", ctx, b"{}")
    except (ssl.SSLError, ConnectionError):
        code = 0  # TLS 1.3 : Nginx peut aussi couper la poignée de main
    assert code in (0, 400)
    assert not entree.etat.journal


def test_seuls_les_put_de_reception_passent(entree: Entree) -> None:
    ctx = entree.contexte(entree.pki / f"{NODE}.crt", entree.pki / f"{NODE}.key")
    assert entree.requete("GET", f"/api/v1/videos/{NODE}/{VIDEO}", ctx)[0] == 403
    assert entree.requete("PUT", "/api/v1/autre/edge-a/x", ctx, b"{}")[0] == 403
    assert entree.requete("GET", "/healthz", ctx)[0] == 404
    assert not entree.etat.journal


def test_edge_revoque_refuse_les_autres_passent(entree: Entree, tmp_path: Path) -> None:
    """Critère de #178 : après révocation et rechargement de Nginx, le certificat volé d'edge-b
    est refusé (400 ou poignée de main coupée), et edge-a envoie toujours tout."""
    vole = tmp_path / "vole"
    vole.mkdir()
    for f in ("edge-b.crt", "edge-b.key"):
        shutil.copy(entree.pki / f, vole / f)
    ctx_vole = entree.contexte(vole / "edge-b.crt", vole / "edge-b.key")
    def essai_vole() -> int:
        try:
            return entree.requete("PUT", "/api/v1/videos/edge-b/x", ctx_vole, b"{}")[0]
        except (ssl.SSLError, ConnectionError):
            return 0  # TLS 1.3 : Nginx peut aussi couper la poignée de main

    assert essai_vole() not in (0, 400)  # avant la révocation, le certificat volé passe

    pki("revoquer", entree.pki, "edge-b")
    entree.recharger()
    # Le rechargement est asynchrone : les anciens processus de Nginx servent encore un instant.
    limite = time.monotonic() + 15
    while essai_vole() not in (0, 400) and time.monotonic() < limite:
        time.sleep(0.5)
    # Une fois la liste en place, chaque essai est refusé et rien n'atteint le Cloud.
    journal_avant = len(entree.etat.journal)
    assert all(code in (0, 400) for code in (essai_vole() for _ in range(5)))
    assert len(entree.etat.journal) == journal_avant

    tous = deposer_tout(tmp_path / "buffer", segments=1, blocs=0)
    e = envoyeur(tmp_path / "buffer", entree, entree.pki / f"{NODE}.crt",
                 entree.pki / f"{NODE}.key")
    for _ in range(20):
        e.passe()
        if not e.a_envoyer():
            break
    assert {chemin(d) for d in tous} <= set(entree.etat.recus)

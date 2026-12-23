"""Autorité de certification et certificats du mTLS (S5-1, D9) : deploy/pki/pki.sh."""

from __future__ import annotations

import os
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

PKI = Path(__file__).resolve().parents[1] / "deploy" / "pki" / "pki.sh"

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl requis")


def pki(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(PKI), *map(str, args)], capture_output=True, text=True,  # noqa: S603
                          check=False)


def openssl(*args: str | Path) -> str:
    return subprocess.run(["openssl", *map(str, args)], capture_output=True, text=True,  # noqa: S603, S607
                          check=True).stdout


@pytest.fixture
def pki_complete(tmp_path: Path) -> Path:
    d = tmp_path / "pki"
    assert pki("ca", d).returncode == 0
    assert pki("serveur", d, "cloud", "DNS:cloud", "IP:127.0.0.1").returncode == 0
    for noeud in ("edge-a", "edge-b"):
        assert pki("client", d, noeud).returncode == 0
    return d


def test_certificats_signes_par_la_ca_avec_le_bon_usage(pki_complete: Path) -> None:
    d = pki_complete
    assert "OK" in openssl("verify", "-CAfile", d / "ca.crt", "-purpose", "sslserver",
                           d / "cloud.crt")
    for noeud in ("edge-a", "edge-b"):
        assert "OK" in openssl("verify", "-CAfile", d / "ca.crt", "-purpose", "sslclient",
                               d / f"{noeud}.crt")
        assert f"CN = {noeud}" in openssl("x509", "-in", d / f"{noeud}.crt", "-noout",
                                          "-subject", "-nameopt", "oneline")
    texte = openssl("x509", "-in", d / "cloud.crt", "-noout", "-text")
    assert "DNS:cloud" in texte and "IP Address:127.0.0.1" in texte
    # Un certificat d'Edge ne peut pas servir de serveur, ni signer d'autres certificats.
    with pytest.raises(subprocess.CalledProcessError):
        openssl("verify", "-CAfile", d / "ca.crt", "-purpose", "sslserver", d / "edge-a.crt")
    assert "CA:FALSE" in openssl("x509", "-in", d / "edge-a.crt", "-noout", "-text")


def test_cles_privees_lisibles_par_le_seul_proprietaire(pki_complete: Path) -> None:
    for cle in pki_complete.glob("*.key"):
        assert stat.S_IMODE(cle.stat().st_mode) == 0o600, cle.name
    assert not list(pki_complete.glob("*.csr"))


def test_idempotent_rien_n_est_refait(pki_complete: Path) -> None:
    avant = {f.name: f.read_bytes() for f in pki_complete.iterdir()}
    for args in (("ca",), ("serveur", "cloud", "DNS:cloud"), ("client", "edge-a")):
        r = pki(args[0], pki_complete, *args[1:])
        assert r.returncode == 0 and "déjà" in r.stdout
    assert {f.name: f.read_bytes() for f in pki_complete.iterdir()} == avant


@pytest.mark.parametrize("args", [
    ("client", "Edge_A"), ("client", "-edge"), ("client", "a/b"),
    ("serveur", "cloud", "cloud"), ("serveur", "cloud", "DNS:a b"), ("inconnue",),
])
def test_entrees_invalides_refusees(pki_complete: Path, args: tuple[str, ...]) -> None:
    r = pki(args[0], pki_complete, *args[1:])
    assert r.returncode != 0 and r.stderr


def test_client_sans_ca_refuse(tmp_path: Path) -> None:
    r = pki("client", tmp_path, "edge-a")
    assert r.returncode != 0 and "CA absente" in r.stderr


def poignee_de_main(d: Path, cert: Path | None, cle: Path | None) -> str:
    """Poignée de main TLS réelle : serveur exigeant un certificat client signé par la CA."""
    serveur_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=d / "ca.crt")
    serveur_ctx.verify_mode = ssl.CERT_REQUIRED
    serveur_ctx.load_cert_chain(d / "cloud.crt", d / "cloud.key")
    ecoute = socket.create_server(("127.0.0.1", 0))
    cn: list[str] = []

    def servir() -> None:
        conn, _ = ecoute.accept()
        try:
            with serveur_ctx.wrap_socket(conn, server_side=True) as tls:
                sujet = dict(x[0] for x in tls.getpeercert()["subject"])
                cn.append(sujet["commonName"])
                tls.sendall(b"ok")
        except (ssl.SSLError, OSError):
            pass

    fil = threading.Thread(target=servir, daemon=True)
    fil.start()
    client_ctx = ssl.create_default_context(cafile=d / "ca.crt")
    if cert:
        client_ctx.load_cert_chain(cert, cle)
    try:
        with socket.create_connection(ecoute.getsockname(), timeout=5) as s, \
                client_ctx.wrap_socket(s, server_hostname="cloud") as tls:
            tls.recv(2)  # TLS 1.3 : le refus du certificat client arrive à la première lecture
    finally:
        fil.join(5)
        ecoute.close()
    return cn[0]


def test_mtls_edge_accepte_faux_edge_refuse(pki_complete: Path, tmp_path: Path) -> None:
    d = pki_complete
    assert poignee_de_main(d, d / "edge-a.crt", d / "edge-a.key") == "edge-a"
    with pytest.raises((ssl.SSLError, ConnectionError)):
        poignee_de_main(d, None, None)  # sans certificat
    autre = tmp_path / "autre-ca"  # certificat bien formé, mais d'une autre autorité
    pki("ca", autre)
    pki("client", autre, "edge-a")
    with pytest.raises((ssl.SSLError, ConnectionError)):
        poignee_de_main(d, autre / "edge-a.crt", autre / "edge-a.key")


def test_aucune_cle_privee_en_clair_dans_le_depot() -> None:
    """Critère de S5-1 : une clé versionnée (CA conservée) est chiffrée par Ansible Vault."""
    racine = PKI.parents[2]
    fichiers = subprocess.run(["git", "ls-files", "-z"], cwd=racine, capture_output=True,  # noqa: S607
                              check=True).stdout.decode().split("\0")
    en_clair = []
    for nom in filter(None, fichiers):
        chemin = racine / nom
        if not chemin.is_file() or chemin.stat().st_size > 1_000_000:
            continue
        contenu = chemin.read_bytes()
        if b"PRIVATE KEY-----" in contenu and not contenu.startswith(b"$ANSIBLE_VAULT"):
            en_clair.append(nom)
    # Les tests et la documentation peuvent citer la chaîne, pas contenir une vraie clé.
    en_clair = [n for n in en_clair if not n.startswith(("tests/", "docs/")) and
                b"-----BEGIN" in (racine / n).read_bytes()]
    assert en_clair == []


ANSIBLE = os.environ.get("ANSIBLE_PLAYBOOK") or shutil.which("ansible-playbook")


@pytest.mark.skipif(ANSIBLE is None, reason="ansible-playbook requis (ANSIBLE_PLAYBOOK)")
def test_role_ansible_pki_idempotent(tmp_path: Path) -> None:
    """Rôle pki sur un inventaire local : certificats copiés, deuxième passage sans changement."""
    (tmp_path / "inv.ini").write_text(
        "[edge]\nedge-a ansible_connection=local\nedge-b ansible_connection=local\n"
        "[cloud]\ncloud ansible_connection=local ansible_host=10.0.0.5\n")

    def jouer() -> str:
        r = subprocess.run(  # noqa: S603
            [ANSIBLE, "-i", str(tmp_path / "inv.ini"), "pki.yml",
             "-e", f"pki_travail={tmp_path / 'travail'}",
             "-e", f"pki_ca_conservee={tmp_path / 'conserve'}",
             "-e", f"pki_destination={tmp_path / 'dest'}/{{{{ inventory_hostname }}}}",
             "-e", f"pki_uid={os.getuid()}", "-e", f"pki_gid={os.getgid()}"],
            cwd=PKI.parents[1] / "ansible", capture_output=True, text=True, check=False,
            env={**os.environ, "ANSIBLE_PYTHON_INTERPRETER": sys.executable,
                 "ANSIBLE_NOCOLOR": "1"})
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout

    jouer()
    dest = tmp_path / "dest"
    assert sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()) == [
        "cloud/ca.crt", "cloud/cloud.crt", "cloud/cloud.key",
        "edge-a/ca.crt", "edge-a/edge-a.crt", "edge-a/edge-a.key",
        "edge-b/ca.crt", "edge-b/edge-b.crt", "edge-b/edge-b.key"]
    assert "IP Address:10.0.0.5" in openssl("x509", "-in", dest / "cloud" / "cloud.crt",
                                            "-noout", "-text")
    assert "changed=0" in jouer().split("PLAY RECAP")[1]

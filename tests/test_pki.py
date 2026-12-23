"""Autorité de certification et certificats du mTLS (S5-1, D9) : deploy/pki/pki.sh."""

from __future__ import annotations

import json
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


def serie_de(cert: Path) -> str:
    """Numéro de série tel qu'openssl l'affiche (zéros de tête compris)."""
    return openssl("x509", "-in", cert, "-noout", "-serial").strip().split("=", 1)[1]


def norme(serie: str) -> str:
    """Forme des numéros de revoquees() : hexadécimal majuscule sans zéro de tête."""
    return serie.lstrip("0").upper()


def revoquees(crl: Path) -> set[str]:
    """Numéros de série de la liste de révocation, en hexadécimal majuscule sans zéro de tête."""
    texte = openssl("crl", "-in", crl, "-noout", "-text")
    return {ligne.split(":", 1)[1].strip().lstrip("0").upper()
            for ligne in texte.splitlines() if "Serial Number:" in ligne}


def verifier_avec_crl(d: Path, cert: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["openssl", "verify", "-crl_check", "-CRLfile", str(d / "crl.pem"),  # noqa: S603, S607
                           "-CAfile", str(d / "ca.crt"), str(cert)],
                          capture_output=True, text=True, check=False)


def test_crl_vide_puis_idempotente(pki_complete: Path) -> None:
    d = pki_complete
    r = pki("crl", d)
    assert r.returncode == 0 and "refaite (absente)" in r.stdout
    assert revoquees(d / "crl.pem") == set()
    avant = (d / "crl.pem").read_bytes()
    r = pki("crl", d)
    assert r.returncode == 0 and "déjà à jour" in r.stdout
    assert (d / "crl.pem").read_bytes() == avant
    for noeud in ("edge-a", "edge-b"):
        assert verifier_avec_crl(d, d / f"{noeud}.crt").returncode == 0


def test_revoquer_un_edge(pki_complete: Path) -> None:
    """Le certificat révoqué échoue à la vérification avec la liste ; edge-b passe toujours."""
    d = pki_complete
    serie = serie_de(d / "edge-a.crt")
    r = pki("revoquer", d, "edge-a")
    assert r.returncode == 0 and serie in r.stdout
    assert norme(serie) in revoquees(d / "crl.pem")
    ancien = d / "revoques" / f"edge-a-{serie}.crt"
    assert ancien.exists() and not (d / "edge-a.key").exists() and not (d / "edge-a.crt").exists()
    refus = verifier_avec_crl(d, ancien)
    assert refus.returncode != 0 and "certificate revoked" in refus.stdout + refus.stderr
    assert verifier_avec_crl(d, d / "edge-b.crt").returncode == 0
    # Le nœud reçoit ensuite un certificat neuf (autre clé, autre série), accepté.
    assert "créé" in pki("client", d, "edge-a").stdout
    assert serie_de(d / "edge-a.crt") != serie
    assert verifier_avec_crl(d, d / "edge-a.crt").returncode == 0
    assert "déjà à jour" in pki("crl", d).stdout


def test_revoquer_avec_serie_est_idempotent(pki_complete: Path) -> None:
    d = pki_complete
    serie = serie_de(d / "edge-a.crt")
    assert pki("revoquer", d, "edge-a", serie).returncode == 0
    pki("client", d, "edge-a")
    neuf = (d / "edge-a.crt").read_bytes()
    for forme in (serie, serie.lower()):
        r = pki("revoquer", d, "edge-a", forme)
        assert r.returncode == 0 and "déjà révoquée" in r.stdout
    assert (d / "edge-a.crt").read_bytes() == neuf
    # Une série qui n'est ni révoquée ni celle du certificat actuel : refus, rien ne change.
    r = pki("revoquer", d, "edge-b", "ABCDEF")
    assert r.returncode != 0 and "pas celle du certificat actuel" in r.stderr
    assert (d / "edge-b.crt").exists()


def test_revoquer_serie_a_zero_de_tete(pki_complete: Path) -> None:
    """Une série sur 16 commence par 0 : openssl l'affiche avec, la liste sans. Les deux formes
    désignent le même certificat (révocation, idempotence, liste)."""
    d = pki_complete
    (d / "ca.srl").write_text("0E" + "0" * 36 + "41\n")  # openssl prend la suivante
    (d / "edge-c.crt").unlink(missing_ok=True)
    assert "créé" in pki("client", d, "edge-c").stdout
    serie = serie_de(d / "edge-c.crt")
    assert serie.startswith("0E")
    r = pki("revoquer", d, "edge-c", serie)
    assert r.returncode == 0 and "révoqué" in r.stdout
    assert norme(serie) in revoquees(d / "crl.pem")
    for forme in (serie, norme(serie), serie.lower()):
        r = pki("revoquer", d, "edge-c", forme)
        assert r.returncode == 0 and "déjà révoquée" in r.stdout
    assert "déjà à jour" in pki("crl", d).stdout


def test_crl_refaite_avant_expiration(pki_complete: Path) -> None:
    """Une liste périmée ferait refuser tous les Edge : elle est refaite dans la marge."""
    d = pki_complete
    pki("crl", d)
    r = subprocess.run([str(PKI), "crl", str(d)], capture_output=True, text=True,  # noqa: S603
                       check=False, env={**os.environ, "PKI_MARGE_CRL": "400"})
    assert r.returncode == 0 and "refaite (expire" in r.stdout


def test_crl_d_une_autre_ca_refaite(pki_complete: Path, tmp_path: Path) -> None:
    d = pki_complete
    autre = tmp_path / "autre"
    pki("ca", autre)
    pki("crl", autre)
    shutil.copy(autre / "crl.pem", d / "crl.pem")
    r = pki("crl", d)
    assert r.returncode == 0 and "pas signée par cette CA" in r.stdout


def test_poignee_de_main_refusee_pour_un_edge_revoque(pki_complete: Path) -> None:
    """Vraie poignée de main TLS, serveur qui vérifie la liste : l'Edge révoqué est refusé."""
    d = pki_complete
    pki("crl", d)
    # Le voleur a une copie de la clé et du certificat ; la révocation détruit ceux de la PKI.
    vole = d.parent / "vole"
    vole.mkdir()
    for f in ("edge-a.crt", "edge-a.key"):
        shutil.copy(d / f, vole / f)
    assert poignee_de_main(d, vole / "edge-a.crt", vole / "edge-a.key", crl=True) == "edge-a"
    pki("revoquer", d, "edge-a")
    with pytest.raises((ssl.SSLError, ConnectionError)):
        poignee_de_main(d, vole / "edge-a.crt", vole / "edge-a.key", crl=True)
    assert poignee_de_main(d, d / "edge-b.crt", d / "edge-b.key", crl=True) == "edge-b"


def test_client_sans_ca_refuse(tmp_path: Path) -> None:
    r = pki("client", tmp_path, "edge-a")
    assert r.returncode != 0 and "CA absente" in r.stderr


def poignee_de_main(d: Path, cert: Path | None, cle: Path | None, *, crl: bool = False) -> str:
    """Poignée de main TLS réelle : serveur exigeant un certificat client signé par la CA.

    `crl` : le serveur vérifie aussi la liste de révocation d/crl.pem, comme Nginx (ssl_crl).
    """
    serveur_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=d / "ca.crt")
    serveur_ctx.verify_mode = ssl.CERT_REQUIRED
    if crl:
        serveur_ctx.load_verify_locations(cafile=d / "crl.pem")
        serveur_ctx.verify_flags |= ssl.VERIFY_CRL_CHECK_LEAF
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

    def jouer(*extra: str) -> str:
        r = subprocess.run(  # noqa: S603
            [ANSIBLE, "-i", str(tmp_path / "inv.ini"), "pki.yml", *extra,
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
        "cloud/ca.crt", "cloud/cloud.crt", "cloud/cloud.key", "cloud/crl.pem",
        "edge-a/ca.crt", "edge-a/edge-a.crt", "edge-a/edge-a.key",
        "edge-b/ca.crt", "edge-b/edge-b.crt", "edge-b/edge-b.key"]
    assert "IP Address:10.0.0.5" in openssl("x509", "-in", dest / "cloud" / "cloud.crt",
                                            "-noout", "-text")
    assert "changed=0" in jouer().split("PLAY RECAP")[1]
    # La base de révocation est conservée avec la CA, pour un déploiement depuis un autre poste.
    assert {f.name for f in (tmp_path / "conserve").iterdir()} >= {"index.txt", "crlnumber",
                                                                   "crl.pem"}

    # Révocation de edge-a par nœud et série : certificat neuf pour edge-a, liste sur le Cloud.
    serie = serie_de(dest / "edge-a" / "edge-a.crt")
    sortie = jouer("-e", json.dumps({"pki_revoquer": {"edge-a": serie}}))
    assert "révoqué" in sortie
    nouvelle = serie_de(dest / "edge-a" / "edge-a.crt")
    assert nouvelle != serie
    crl = dest / "cloud" / "crl.pem"
    assert norme(serie) in revoquees(crl) and norme(nouvelle) not in revoquees(crl)
    assert norme(serie) in revoquees(tmp_path / "conserve" / "crl.pem")
    # Rejouer la même demande ne révoque pas le certificat neuf : rien ne change.
    assert "changed=0" in jouer("-e", json.dumps({"pki_revoquer": {"edge-a": serie}})
                                ).split("PLAY RECAP")[1]
    assert serie_de(dest / "edge-a" / "edge-a.crt") == nouvelle

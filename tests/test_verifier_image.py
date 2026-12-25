"""Script de vérification des images au déploiement (deploy/images/verifier_image.sh, S5-3).

cosign est remplacé par un faux binaire qui note ses arguments et réussit ou échoue à la
demande : on vérifie les règles du script (empreinte exigée, identité attendue, refus quand
la signature manque), pas cosign lui-même. La vraie signature et le refus d'une image non
signée sont vérifiés par le workflow « Images ».
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "images" / "verifier_image.sh"
EMPREINTE = "sha256:" + "ab" * 32
IMAGE = f"ghcr.io/mentalist011101/vidp-edge/cloud@{EMPREINTE}"
IDENTITE_MAIN = (
    "https://github.com/mentalist011101/vidp-edge/.github/workflows/images.yml@refs/heads/main"
)


@pytest.fixture()
def faux_cosign(tmp_path: Path):
    """Faux cosign : écrit ses arguments (un par ligne) dans appels.txt, échoue si
    COSIGN_ECHEC vaut la sous-commande (verify ou verify-attestation)."""
    binaire = tmp_path / "cosign"
    binaire.write_text(
        "#!/usr/bin/env bash\n"
        'printf "%s\\n" "$@" >> "$APPELS"; echo "--" >> "$APPELS"\n'
        'if [ "${COSIGN_ECHEC:-}" = "$1" ]; then echo "no signatures found" >&2; exit 1; fi\n'
        'echo "[{\\"critical\\": {}}]"\n'
    )
    binaire.chmod(0o755)
    return binaire


def lancer(faux: Path, *args: str, echec: str = "", **env: str):
    appels = faux.parent / "appels.txt"
    appels.unlink(missing_ok=True)
    environnement = {k: v for k, v in os.environ.items() if not k.startswith("VIDP_COSIGN_")}
    environnement |= {"COSIGN": str(faux), "APPELS": str(appels), "COSIGN_ECHEC": echec, **env}
    resultat = subprocess.run(  # noqa: S603
        ["bash", str(SCRIPT), *args],  # noqa: S607
        capture_output=True, text=True, env=environnement,
        check=False,
    )
    lus = appels.read_text().split("--\n") if appels.exists() else []
    return resultat, [a.split() for a in lus if a.strip()]


def test_image_signee_acceptee(faux_cosign: Path) -> None:
    r, appels = lancer(faux_cosign, IMAGE)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == IMAGE
    assert appels == [["verify", "--certificate-identity", IDENTITE_MAIN,
                       "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com",
                       IMAGE]]


def test_image_non_signee_refusee(faux_cosign: Path) -> None:
    r, _ = lancer(faux_cosign, IMAGE, echec="verify")
    assert r.returncode == 1
    assert r.stdout == ""
    assert "REFUSÉE" in r.stderr and "pas de signature valide" in r.stderr
    assert "no signatures found" in r.stderr


@pytest.mark.parametrize("ref", [
    "ghcr.io/mentalist011101/vidp-edge/cloud:abc123",
    "ghcr.io/mentalist011101/vidp-edge/cloud",
    "ghcr.io/mentalist011101/vidp-edge/cloud@sha256:court",
])
def test_reference_sans_empreinte_refusee_sans_appeler_cosign(faux_cosign: Path, ref: str) -> None:
    r, appels = lancer(faux_cosign, ref)
    assert r.returncode == 1
    assert "empreinte" in r.stderr
    assert appels == []


def test_sbom_exige(faux_cosign: Path) -> None:
    r, appels = lancer(faux_cosign, "--sbom", IMAGE)
    assert r.returncode == 0, r.stderr
    assert [a[:3] for a in appels] == [["verify", "--certificate-identity", IDENTITE_MAIN],
                                       ["verify-attestation", "--type", "cyclonedx"]]
    r, _ = lancer(faux_cosign, "--sbom", IMAGE, echec="verify-attestation")
    assert r.returncode == 1
    assert "attestation SBOM" in r.stderr


def test_hors_ligne_image_enregistree(faux_cosign: Path, tmp_path: Path) -> None:
    dossier = tmp_path / "cloud"
    dossier.mkdir()
    racine = tmp_path / "trusted_root.json"
    racine.write_text("{}")
    r, appels = lancer(faux_cosign, "--local", str(dossier), "--racine", str(racine))
    assert r.returncode == 0, r.stderr
    assert appels[0][-4:] == ["--trusted-root", str(racine), "--local-image", str(dossier)]


def test_racine_absente_refusee(faux_cosign: Path, tmp_path: Path) -> None:
    r, appels = lancer(faux_cosign, "--racine", str(tmp_path / "absente.json"), IMAGE)
    assert r.returncode == 1
    assert "racine de confiance introuvable" in r.stderr
    assert appels == []


def test_identite_et_registre_http(faux_cosign: Path) -> None:
    identite = "https://github.com/mentalist011101/vidp-edge/.github/workflows/images.yml@refs/pull/7/merge"
    r, appels = lancer(faux_cosign, "--registre-http", IMAGE, VIDP_COSIGN_IDENTITE=identite)
    assert r.returncode == 0, r.stderr
    assert appels[0][2] == identite
    assert "--allow-http-registry" in appels[0]


@pytest.mark.parametrize("args", [[], [IMAGE, IMAGE], ["--inconnue", IMAGE]])
def test_appel_incorrect(faux_cosign: Path, args: list[str]) -> None:
    r, appels = lancer(faux_cosign, *args)
    assert r.returncode == 2
    assert appels == []


def test_cache_evite_le_reseau_apres_une_verification_reussie(faux_cosign: Path,
                                                              tmp_path: Path) -> None:
    """#254 : premier passage en ligne, fiche écrite ; le second n'appelle plus cosign."""
    cache = tmp_path / "signatures"
    r, appels = lancer(faux_cosign, "--cache", str(cache), IMAGE)
    assert r.returncode == 0, r.stderr
    assert len(appels) == 1
    fiche = cache / f"{'ab' * 32}.verifiee"
    assert f"reference={IMAGE}" in fiche.read_text()
    assert not list(cache.glob(".fiche.*"))   # écriture par renommage
    r, appels = lancer(faux_cosign, "--cache", str(cache), IMAGE, echec="verify")
    assert r.returncode == 0, r.stderr   # cosign aurait échoué (pas de réseau) : non appelé
    assert appels == [] and r.stdout.strip() == IMAGE and "(cache)" in r.stderr


def test_cache_reverifie_si_l_exigence_change(faux_cosign: Path, tmp_path: Path) -> None:
    """Autre identité, ou SBOM exigée en plus : la fiche ne suffit pas, cosign est rappelé."""
    cache = tmp_path / "signatures"
    assert lancer(faux_cosign, "--cache", str(cache), IMAGE)[0].returncode == 0
    autre = "https://github.com/mentalist011101/vidp-edge/.github/workflows/images.yml@refs/heads/x"
    r, appels = lancer(faux_cosign, "--cache", str(cache), IMAGE, VIDP_COSIGN_IDENTITE=autre)
    assert r.returncode == 0 and len(appels) == 1
    r, appels = lancer(faux_cosign, "--cache", str(cache), "--sbom", IMAGE)
    assert r.returncode == 0 and len(appels) == 2


def test_cache_jamais_rempli_par_un_echec(faux_cosign: Path, tmp_path: Path) -> None:
    cache = tmp_path / "signatures"
    r, _ = lancer(faux_cosign, "--cache", str(cache), IMAGE, echec="verify")
    assert r.returncode == 1 and "REFUSÉE" in r.stderr
    assert not cache.exists() or not list(cache.iterdir())
    r, appels = lancer(faux_cosign, "--cache", str(cache), IMAGE, echec="verify")
    assert r.returncode == 1 and len(appels) == 1   # toujours revérifiée


def test_cache_fiche_modifiee_ignoree(faux_cosign: Path, tmp_path: Path) -> None:
    """Une fiche qui nomme une autre image (même empreinte, autre dépôt) ne vaut pas."""
    cache = tmp_path / "signatures"
    cache.mkdir()
    (cache / f"{'ab' * 32}.verifiee").write_text(
        f"reference=ghcr.io/autre/depot@{EMPREINTE}\nidentite={IDENTITE_MAIN}\n"
        "emetteur=https://token.actions.githubusercontent.com\nsbom=0\nverifiee_le=x\n")
    r, appels = lancer(faux_cosign, "--cache", str(cache), IMAGE)
    assert r.returncode == 0 and len(appels) == 1

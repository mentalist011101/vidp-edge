"""Bilan d'une analyse Trivy et règle de blocage (deploy/images/bilan_trivy.py, S5-3)."""

from __future__ import annotations

import json
from pathlib import Path

from deploy.images.bilan_trivy import bilan, cve_distinctes, main, paquets_touches, vulnerabilites


def vuln(ident: str, gravite: str, correctif: str = "", paquet: str = "openssl") -> dict:
    return {"VulnerabilityID": ident, "PkgName": paquet, "InstalledVersion": "1.0",
            "FixedVersion": correctif, "Severity": gravite}


RAPPORT = {
    "Results": [
        {"Target": "debian 12", "Vulnerabilities": [
            vuln("CVE-1", "CRITICAL"),  # sans correctif : compté, pas bloquant
            vuln("CVE-2", "HIGH", "1.1"),
            vuln("CVE-3", "LOW"),
        ]},
        {"Target": "Python", "Vulnerabilities": None},
        {"Target": "Python", "Vulnerabilities": [vuln("CVE-2", "HIGH", "1.1")]},  # doublon
    ]
}


def test_doublons_ignores() -> None:
    idents = sorted(v["VulnerabilityID"] for v in vulnerabilites(RAPPORT))
    assert idents == ["CVE-1", "CVE-2", "CVE-3"]
    assert vulnerabilites({"Results": None}) == []


def test_critique_sans_correctif_acceptee() -> None:
    texte, accepte = bilan(RAPPORT, "edge")
    assert accepte
    assert "edge — acceptée" in texte
    assert "| CRITICAL | 1 | 0 | 1 |" in texte
    assert "| HIGH | 1 | 1 | 1 |" in texte
    assert "Paquets les plus touchés (critiques et hautes) : openssl (2)" in texte
    assert "Critiques : `CVE-1` (openssl)" in texte


def test_cve_distinctes_et_paquets_touches() -> None:
    vulns = [vuln("CVE-7", "HIGH", paquet=p) for p in ("libkrb5-3", "libk5crypto3")]
    vulns += [vuln("CVE-8", "CRITICAL", paquet="libkrb5-3"), vuln("CVE-9", "LOW")]
    assert cve_distinctes(vulns) == {"HIGH": 1, "CRITICAL": 1, "LOW": 1}
    assert paquets_touches(vulns) == [("libkrb5-3", 2), ("libk5crypto3", 1)]
    assert paquets_touches(vulns, n=1) == [("libkrb5-3", 2)]


def test_critique_avec_correctif_bloquee() -> None:
    rapport = {"Results": [{"Vulnerabilities": [vuln("CVE-9", "CRITICAL", "3.0.15", "libssl3")]}]}
    texte, accepte = bilan(rapport, "cloud")
    assert not accepte
    assert "BLOQUÉE" in texte
    assert "`CVE-9` libssl3 1.0 → 3.0.15" in texte


def test_main_code_de_sortie(tmp_path: Path, capsys) -> None:
    rapport = tmp_path / "r.json"
    rapport.write_text(json.dumps(RAPPORT))
    assert main([str(rapport), "--image", "edge"]) == 0
    rapport.write_text(json.dumps({"Results": [{"Vulnerabilities": [vuln("X", "CRITICAL", "2")]}]}))
    assert main([str(rapport), "--image", "edge"]) == 1
    assert "BLOQUÉE" in capsys.readouterr().out

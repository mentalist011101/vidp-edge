"""Bilan d'une analyse Trivy (S5-3, D9) : comptes par gravité, et règle de blocage.

    python deploy/images/bilan_trivy.py rapport.json --image cloud >> "$GITHUB_STEP_SUMMARY"

Règle : l'image est **bloquée** (code 1) si elle contient une vulnérabilité **critique pour
laquelle un correctif existe** (version corrigée connue). Les autres sont comptées et listées
dans le rapport complet (artefact de la CI), sans bloquer : une vulnérabilité sans correctif ne
se règle pas en reconstruisant l'image, et bloquer dessus empêcherait tout déploiement.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

GRAVITES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")
GRAVES = ("CRITICAL", "HIGH")
TOP_PAQUETS = 10


def vulnerabilites(rapport: dict[str, Any]) -> list[dict[str, Any]]:
    """Toutes les vulnérabilités du rapport, toutes cibles confondues (paquets du système,
    paquets Python…), sans doublon (même identifiant, même paquet, même version)."""
    vues: dict[tuple[str, str, str], dict[str, Any]] = {}
    for resultat in rapport.get("Results") or []:
        for v in resultat.get("Vulnerabilities") or []:
            cle = (v.get("VulnerabilityID", ""), v.get("PkgName", ""),
                   v.get("InstalledVersion", ""))
            vues.setdefault(cle, v)
    return list(vues.values())


def corrigible(v: dict[str, Any]) -> bool:
    return bool(v.get("FixedVersion"))


def bloquantes(vulns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Vulnérabilités critiques avec correctif : elles bloquent la publication."""
    return [v for v in vulns if v.get("Severity") == "CRITICAL" and corrigible(v)]


def cve_distinctes(vulns: list[dict[str, Any]]) -> Counter[str]:
    """Nombre d'identifiants distincts par gravité. Une même faille compte autant de fois que
    de paquets touchés dans « Vulnérabilités » (krb5 : quatre paquets binaires), une seule ici."""
    gravite: dict[str, str] = {}
    for v in vulns:
        gravite.setdefault(v.get("VulnerabilityID", ""), v.get("Severity", "UNKNOWN"))
    return Counter(gravite.values())


def paquets_touches(vulns: list[dict[str, Any]], n: int = TOP_PAQUETS) -> list[tuple[str, int]]:
    """Les n paquets qui portent le plus de vulnérabilités critiques ou hautes."""
    graves = Counter(v.get("PkgName", "") for v in vulns if v.get("Severity") in GRAVES)
    return sorted(graves.items(), key=lambda p: (-p[1], p[0]))[:n]


def bilan(rapport: dict[str, Any], image: str) -> tuple[str, bool]:
    """Texte Markdown du bilan, et vrai si l'image passe la règle."""
    vulns = vulnerabilites(rapport)
    total = Counter(v.get("Severity", "UNKNOWN") for v in vulns)
    avec_correctif = Counter(v.get("Severity", "UNKNOWN") for v in vulns if corrigible(v))
    distinctes = cve_distinctes(vulns)
    bloque = bloquantes(vulns)
    lignes = [
        f"### Trivy : {image} — {'BLOQUÉE' if bloque else 'acceptée'}",
        "",
        "| Gravité | Vulnérabilités | dont avec correctif | CVE distinctes |",
        "|---|---:|---:|---:|",
        *(f"| {g} | {total[g]} | {avec_correctif[g]} | {distinctes[g]} |" for g in GRAVITES),
        "",
    ]
    if critiques := sorted({(v.get("VulnerabilityID", ""), v.get("PkgName", ""))
                            for v in vulns if v.get("Severity") == "CRITICAL"}):
        lignes += ["Critiques : " + ", ".join(f"`{i}` ({p})" for i, p in critiques), ""]
    if touches := paquets_touches(vulns):
        lignes += ["Paquets les plus touchés (critiques et hautes) : "
                   + ", ".join(f"{nom} ({n})" for nom, n in touches), ""]
    if bloque:
        lignes += ["Critiques avec correctif (bloquantes) :", ""]
        lignes += [
            f"- `{v.get('VulnerabilityID')}` {v.get('PkgName')} {v.get('InstalledVersion')}"
            f" → {v.get('FixedVersion')}"
            for v in sorted(bloque,
                            key=lambda v: (v.get("PkgName", ""), v.get("VulnerabilityID", "")))
        ]
        lignes.append("")
    return "\n".join(lignes), not bloque


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("rapport", type=Path, help="rapport JSON de `trivy image --format json`")
    parser.add_argument("--image", required=True, help="nom de l'image, pour le titre")
    args = parser.parse_args(argv)
    texte, accepte = bilan(json.loads(args.rapport.read_text()), args.image)
    print(texte)
    return 0 if accepte else 1


if __name__ == "__main__":
    sys.exit(main())

"""Vérifie que l'observation reçoit chaque job attendu de chaque nœud (S5-4 c).

Lit sur l'entrée standard une réponse vectorielle de Prometheus (`up==1`) ou de Loki (même format,
par exemple `sum by (node, service) (count_over_time({job="vidp"}[30m]))`) et reçoit en arguments
les couples attendus `nœud:valeur`. La valeur est le libellé `job`, ou celui donné par
`--etiquette` (par exemple `service` pour Loki). Code 0 si tous sont présents, 1 sinon.

    curl -s 'http://127.0.0.1:9090/api/v1/query?query=up==1' \\
      | python3 verifier_metriques.py edge-a:edge edge-a:ebpf cloud:cloud
"""

from __future__ import annotations

import json
import sys


def presents(reponse: dict, etiquette: str = "job") -> set[tuple[str, str]]:
    """Couples (nœud, valeur de l'étiquette) des séries de la réponse."""
    return {
        (r["metric"].get("node", ""), r["metric"].get(etiquette, ""))
        for r in reponse.get("data", {}).get("result", [])
    }


def manquants(reponse: dict, attendus: list[str], etiquette: str = "job") -> list[str]:
    """Couples `nœud:valeur` attendus absents de la réponse."""
    trouves = presents(reponse, etiquette)
    return [a for a in attendus if tuple(a.split(":", 1)) not in trouves]


def main(arguments: list[str]) -> int:
    etiquette = "job"
    if arguments[:1] == ["--etiquette"]:
        etiquette, arguments = arguments[1], arguments[2:]
    try:
        reponse = json.load(sys.stdin)
    except json.JSONDecodeError:
        print("réponse de Prometheus illisible")
        return 1
    absents = manquants(reponse, arguments, etiquette)
    print("présents :", " ".join(sorted(f"{n}:{j}" for n, j in presents(reponse, etiquette))))
    if absents:
        print("manquants :", " ".join(absents))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

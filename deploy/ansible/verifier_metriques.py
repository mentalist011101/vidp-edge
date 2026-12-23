"""Vérifie que le Prometheus de l'observation reçoit chaque job attendu de chaque nœud (S5-4 c).

Lit sur l'entrée standard la réponse de `GET /api/v1/query?query=up==1` et reçoit en arguments
les couples attendus `nœud:job`. Code 0 si tous sont présents, 1 sinon (manquants affichés).

    curl -s 'http://127.0.0.1:9090/api/v1/query?query=up==1' \\
      | python3 verifier_metriques.py edge-a:edge edge-a:ebpf cloud:cloud
"""

from __future__ import annotations

import json
import sys


def presents(reponse: dict) -> set[tuple[str, str]]:
    """Couples (nœud, job) des séries `up` de la réponse."""
    return {
        (r["metric"].get("node", ""), r["metric"].get("job", ""))
        for r in reponse.get("data", {}).get("result", [])
    }


def manquants(reponse: dict, attendus: list[str]) -> list[str]:
    """Couples `nœud:job` attendus absents de la réponse."""
    trouves = presents(reponse)
    return [a for a in attendus if tuple(a.split(":", 1)) not in trouves]


def main(arguments: list[str]) -> int:
    try:
        reponse = json.load(sys.stdin)
    except json.JSONDecodeError:
        print("réponse de Prometheus illisible")
        return 1
    absents = manquants(reponse, arguments)
    print("présents :", " ".join(sorted(f"{n}:{j}" for n, j in presents(reponse))))
    if absents:
        print("manquants :", " ".join(absents))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

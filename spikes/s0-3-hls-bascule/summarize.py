"""S0-3 — Résume les essais de lecture et applique la règle de décision.

Usage :
    python summarize.py results/
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

DECISION_BROWSERS = ("chrome", "firefox")
DECISION_SCENARIOS = ("substituted_vod", "substituted_event")


def extra_wall_s(m: dict) -> float | None:
    """Temps réel du démarrage à la fin, moins la durée lue : ~0 si aucune pause cachée."""
    ended = [e for e in m["events"] if e["type"] == "ended"]
    if not ended or m["firstPlayingMs"] is None:
        return None
    start_ct = next((e["ct"] for e in m["events"] if e["type"] == "playing"), 0.0)
    return (ended[0]["t"] - m["firstPlayingMs"]) / 1000 - (ended[0]["ct"] - start_ct)


def continuous(a: dict) -> bool:
    return a["reached_end"] and not a["fatal_errors"] and a["stalls_over_limit"] == 0


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "results")
    runs: dict[tuple[str, str], list[dict]] = defaultdict(list)
    versions: dict[str, str] = {}
    hls_version = None
    for f in sorted(out.glob("*/*.json")):
        r = json.loads(f.read_text())
        r["analysis"]["extra_wall_s"] = extra_wall_s(r["metrics"])
        runs[(r["browser"], r["scenario"])].append(r["analysis"])
        versions[r["browser"]] = r["browser_version"]
        hls_version = hls_version or r["metrics"].get("hlsVersion")

    lines = [
        "| Navigateur | Scénario | Essais continus | Arrêt max (s) | Arrêts > 1 s "
        "| Démarrage médian (ms) | Hauteur affichée 18-30 s | Erreurs non fatales "
        "| Temps réel − durée lue, max (s) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for (browser, scenario), items in sorted(runs.items()):
        ok = sum(continuous(a) for a in items)
        startups = sorted(a["startup_ms"] for a in items if a["startup_ms"] is not None)
        heights = sorted({h for a in items for h in a["heights_in_18_30s"]})
        extras = [a["extra_wall_s"] for a in items if a["extra_wall_s"] is not None]
        lines.append(
            f"| {browser} {versions[browser]} | {scenario} | {ok}/{len(items)} | "
            f"{max(a['max_stall_s'] for a in items):.2f} | "
            f"{sum(a['stalls_over_limit'] for a in items)} | "
            f"{startups[len(startups) // 2] if startups else '—'} | {heights} | "
            f"{sum(a['nonfatal_errors'] for a in items)} | "
            f"{max(extras, default=float('nan')):.2f} |"
        )
    decisive = [
        a
        for (b, s), items in runs.items()
        if b in DECISION_BROWSERS and s in DECISION_SCENARIOS
        for a in items
    ]
    tested = {b for (b, _) in runs}
    complete = all(b in tested for b in DECISION_BROWSERS)
    if complete and decisive and all(continuous(a) for a in decisive):
        verdict = "Option A retenue : lecture continue dans Chrome et Firefox."
    elif complete:
        verdict = "Option C : la lecture n'est pas continue dans Chrome et Firefox."
    else:
        verdict = "Incomplet : Chrome ou Firefox n'a pas pu être testé."
    lines += ["", f"hls.js {hls_version}. **Verdict (règle de la fiche)** : {verdict}"]
    print("\n".join(lines))


if __name__ == "__main__":
    main()

"""S0-3 — Lit les listes de test dans des navigateurs sans écran et mesure les arrêts.

Usage :
    python test_playback.py --reps 3 --out results/

Pour chaque navigateur (Chrome, Firefox, WebKit) et chaque scénario, ouvre player.html
avec Playwright, attend la fin de la lecture, et écrit les mesures brutes en JSON.

Un « arrêt » est une période où la position de lecture n'avance pas alors que la vidéo
n'est ni en pause ni finie, après le premier démarrage (le temps de démarrage est
rapporté à part). Échantillonnage toutes les 100 ms.
"""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright
from server import serve

PORT = 8765
MEDIA_S = 59.9
TIMEOUT_S = 150
STALL_LIMIT_S = 1.0  # règle de la fiche : pas d'arrêt de plus de 1 s
SUB_RANGE = (18.0, 30.0)  # 4e et 5e segments (360p dans la liste substituée)

SCENARIOS = {
    "control_vod": "/media/control.m3u8",
    "substituted_vod": "/media/substituted.m3u8",
    "control_event": "/event/{run}/control.m3u8",
    "substituted_event": "/event/{run}/substituted.m3u8",
}
BROWSERS = {
    "chrome": ("chromium", "chrome"),
    "firefox": ("firefox", None),
    "webkit": ("webkit", None),
}


def stalls(samples: list[dict], first_playing_ms: int | None) -> list[dict]:
    """Périodes sans progression de la lecture (hors pause et fin), en secondes."""
    if first_playing_ms is None:
        return []
    out, last_move_t, last_ct = [], None, None
    for s in samples:
        if s["t"] < first_playing_ms or s["paused"] or s["ended"]:
            last_move_t, last_ct = s["t"], s["ct"]
            continue
        if last_ct is not None and s["ct"] <= last_ct + 1e-3:
            continue  # pas d'avance : on garde le début de l'arrêt
        if last_move_t is not None:
            gap = (s["t"] - last_move_t) / 1000
            if gap >= 0.3:  # au-delà du pas d'échantillonnage et de la gigue du minuteur
                out.append({"at_ct": last_ct, "duration_s": round(gap - 0.1, 2)})
        last_move_t, last_ct = s["t"], s["ct"]
    return out


def analyse(m: dict) -> dict:
    st = stalls(m["samples"], m["firstPlayingMs"])
    last = m["samples"][-1] if m["samples"] else {"ct": 0}
    heights = sorted(
        {s["h"] for s in m["samples"] if SUB_RANGE[0] + 1 < s["ct"] < SUB_RANGE[1] - 1}
    )
    return {
        "reached_end": bool(m["done"]) and last["ct"] >= MEDIA_S - 1,
        "final_ct": last["ct"],
        "startup_ms": m["firstPlayingMs"],
        "stalls": st,
        "max_stall_s": max((s["duration_s"] for s in st), default=0.0),
        "stalls_over_limit": sum(s["duration_s"] > STALL_LIMIT_S for s in st),
        "fatal_errors": [e for e in m["hlsErrors"] if e["fatal"]],
        "nonfatal_errors": len([e for e in m["hlsErrors"] if not e["fatal"]]),
        "heights_in_18_30s": heights,
        "dropped_frames": last.get("dropped"),
    }


def run_one(browser, scenario: str, path: str) -> dict:
    page = browser.new_page()
    url = f"http://127.0.0.1:{PORT}/player.html?src=" + path.format(run=uuid.uuid4().hex[:8])
    page.goto(url)
    try:
        page.wait_for_function(
            "window.__metrics && window.__metrics.done", timeout=TIMEOUT_S * 1000
        )
    except PlaywrightError:
        pass  # on garde les mesures partielles : lecture non terminée
    metrics = page.evaluate("window.__metrics")
    page.close()
    return {"scenario": scenario, "metrics": metrics, "analysis": analyse(metrics)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--out", type=Path, default=Path("results"))
    parser.add_argument("--browsers", default=",".join(BROWSERS))
    args = parser.parse_args()

    server = serve(PORT)
    with sync_playwright() as p:
        for name in args.browsers.split(","):
            engine, channel = BROWSERS[name]
            try:
                browser = (
                    getattr(p, engine).launch(channel=channel)
                    if channel
                    else getattr(p, engine).launch()
                )
            except PlaywrightError as e:
                print(f"{name} : lancement impossible ({e})")
                continue
            (args.out / name).mkdir(parents=True, exist_ok=True)
            for rep in range(
                1, args.reps + 1
            ):  # essais alternés : tous les scénarios à chaque répétition
                for scenario, path in SCENARIOS.items():
                    r = run_one(browser, scenario, path)
                    r.update(browser=name, browser_version=browser.version, rep=rep)
                    (args.out / name / f"{scenario}_r{rep}.json").write_text(
                        json.dumps(r, indent=1)
                    )
                    a = r["analysis"]
                    print(
                        f"{name} {scenario} r{rep} : fin={a['reached_end']} "
                        f"arrêt max={a['max_stall_s']} s, "
                        f"hauteurs 18-30 s={a['heights_in_18_30s']}, "
                        f"erreurs fatales={len(a['fatal_errors'])}"
                    )
            browser.close()
    server.shutdown()


if __name__ == "__main__":
    main()

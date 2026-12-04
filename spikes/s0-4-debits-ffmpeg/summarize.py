"""S0-4 — Résume les mesures de run_all.sh et applique la règle de décision.

Usage :
    python summarize.py results/ [--criterion max_segment|mean]

Débit d'un segment = taille du fichier .ts × 8 / durée annoncée (ce qui traverse le WAN,
audio et enveloppe MPEG-TS compris). Le débit « vidéo seule » ne compte que les paquets
vidéo. Le dernier segment, plus court, est exclu des maximums.
"""

from __future__ import annotations

import argparse
import statistics
from pathlib import Path

CAPS_KBIT = {"360p": 800, "480p": 1500}  # plafonds vidéo (run_all.sh, hypothèse de D4)
MIN_SEGMENT_S = 5.0
CUT_S = 120  # coupure de 2 min
LINKS_MBIT = (5, 10)


def load(run: Path, res: str) -> list[tuple[float, int, int]]:
    """[(durée s, octets du fichier, octets vidéo)] pour chaque segment."""
    rows = [line.split() for line in (run / f"segments_{res}.tsv").read_text().splitlines()]
    video = [int(x) for x in (run / f"video_bytes_{res}.txt").read_text().split()]
    return [(float(d), int(b), v) for (d, b), v in zip(rows, video, strict=True)]


def kbit(bytes_: float, seconds: float) -> float:
    return bytes_ * 8 / seconds / 1000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("results", type=Path, nargs="?", default=Path("results"))
    parser.add_argument("--criterion", choices=["max_segment", "mean"], default="max_segment")
    args = parser.parse_args()

    durations = {
        line.split()[0]: float(line.split()[2].rstrip("s"))
        for line in (args.results / "videos.txt").read_text().splitlines()
    }
    lines = [
        "| Vidéo | Préréglage | CPU s / min de vidéo (moy. [min–max]) | Résolution "
        "| Débit moyen total | Débit moyen vidéo | Max segment total | Max segment vidéo "
        "| Taille segment médiane / max | Sous le plafond |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    totals: dict[str, dict[str, float]] = {}
    under: dict[str, dict[str, bool]] = {}
    cpu_cost: dict[str, dict[str, float]] = {}
    for vdir in sorted(p for p in args.results.iterdir() if p.is_dir()):
        video = vdir.name
        minutes = durations[video] / 60
        for pdir in sorted(vdir.iterdir()):
            preset = pdir.name
            reps = sorted(pdir.iterdir())
            cpu = []
            for rep in reps:
                _, user, sys_, _ = (rep / "time.txt").read_text().split()[-4:]
                cpu.append((float(user) + float(sys_)) / minutes)
            cpu_cost.setdefault(video, {})[preset] = statistics.mean(cpu)
            ok_all = True
            total_kbit = 0.0
            for res, cap in CAPS_KBIT.items():
                segs = load(reps[0], res)  # tailles identiques d'une répétition à l'autre
                dur = sum(d for d, _, _ in segs)
                full = [s for s in segs if s[0] >= MIN_SEGMENT_S]
                mean_tot = kbit(sum(b for _, b, _ in segs), dur)
                mean_vid = kbit(sum(v for _, _, v in segs), dur)
                max_tot = max(kbit(b, d) for d, b, _ in full)
                max_vid = max(kbit(v, d) for d, _, v in full)
                sizes = sorted(b for _, b, _ in full)
                metric = max_vid if args.criterion == "max_segment" else mean_vid
                ok = metric <= cap
                ok_all &= ok
                total_kbit += mean_tot
                lines.append(
                    f"| {video} | {preset} | {statistics.mean(cpu):.1f} "
                    f"[{min(cpu):.1f}–{max(cpu):.1f}] | {res} | {mean_tot:.0f} kbit/s "
                    f"| {mean_vid:.0f} kbit/s | {max_tot:.0f} kbit/s | {max_vid:.0f} kbit/s "
                    f"| {sizes[len(sizes) // 2] / 1e6:.2f} / {sizes[-1] / 1e6:.2f} Mo "
                    f"| {'oui' if ok else 'non'} (plafond {cap}) |"
                )
            totals.setdefault(video, {})[preset] = total_kbit
            under.setdefault(video, {})[preset] = ok_all

    print("\n".join(lines))
    crit = "max par segment" if args.criterion == "max_segment" else "moyenne"
    print(f"\nCritère du plafond : débit vidéo ({crit}) ≤ plafond, pour 360p et 480p.\n")

    presets = sorted({p for v in under.values() for p in v})
    eligible = [p for p in presets if all(under[v].get(p, False) for v in under)]
    if eligible:
        best = min(eligible, key=lambda p: statistics.mean(cpu_cost[v][p] for v in cpu_cost))
        print(f"**Verdict (règle de la fiche)** : préréglage retenu = {best}.\n")
    else:
        best = None
        print("**Verdict** : aucun préréglage ne reste sous le plafond sur toutes les vidéos.\n")

    if best:
        print(
            "| Vidéo | Débit total 360p + 480p | Coupure de 2 min | Rattrapage à 5 Mbit/s "
            "| Rattrapage à 10 Mbit/s |"
        )
        print("|---|---|---|---|---|")
        for video, by_preset in totals.items():
            r = by_preset[best] / 1000  # Mbit/s
            volume_mbit = r * CUT_S
            catch = [
                f"{volume_mbit / (link - r):.0f} s" if link > r else "jamais" for link in LINKS_MBIT
            ]
            print(
                f"| {video} | {r:.2f} Mbit/s | {volume_mbit / 8:.1f} Mo | {catch[0]} | {catch[1]} |"
            )
        print(
            "\nRattrapage = volume accumulé / (débit du lien − débit produit en direct), "
            "comme dans D4 ; métadonnées négligées."
        )


if __name__ == "__main__":
    main()

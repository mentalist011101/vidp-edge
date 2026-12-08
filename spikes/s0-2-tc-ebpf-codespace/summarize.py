"""S0-2 — Résume les résultats bruts de run_spike.sh et applique la règle de décision.

Usage :
    python summarize.py results/
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TARGET_MBIT = 5.0
TOLERANCE = 0.10  # un bridage « fonctionne » si le débit mesuré est à ±10 % de la consigne


def mbit(path: Path) -> float | None:
    """Débit reçu (Mbit/s) d'un essai iperf3, ou None si l'essai a échoué."""
    data = json.loads(path.read_text())
    if "error" in data:
        return None
    return data["end"]["sum_received"]["bits_per_second"] / 1e6


def cut_analysis(out: Path) -> dict[str, float | int]:
    times = dict(line.split(": ") for line in (out / "2_cut_times.txt").read_text().splitlines())
    start, end = float(times["cut_start_epoch"]), float(times["cut_end_epoch"])
    replies = [
        float(m.group(1))
        for m in re.finditer(
            r"^\[(\d+\.\d+)\] \d+ bytes from", (out / "2_cut_ping.txt").read_text(), re.M
        )
    ]
    during = [t for t in replies if start + 0.5 < t < end]  # 0,5 s : ping en vol au début
    after = [t for t in replies if t >= end]

    iperf = json.loads((out / "2_cut_iperf.json").read_text())
    t0 = iperf["start"]["timestamp"]["timesecs"]
    intervals = [
        (t0 + i["sum"]["start"], i["sum"]["bits_per_second"] / 1e6) for i in iperf["intervals"]
    ]
    tcp_back = [t for t, rate in intervals if t >= end and rate > 0.1]
    return {
        "cut_s": round(end - start, 2),
        "ping_replies_during_cut": len(during),
        "ping_recovery_s": round(after[0] - end, 2) if after else -1,
        "tcp_recovery_s": round(tcp_back[0] - end, 2) if tcp_back else -1,
        "tcp_rate_per_s": [round(r, 2) for _, r in intervals],
    }


def ebpf_analysis(out: Path) -> dict[str, dict[str, float]]:
    text = (out / "4_bpftrace.txt").read_text()
    counted = {m.group(1): int(m.group(2)) for m in re.finditer(r"@bytes\[([\d.]+)\]: (\d+)", text)}
    result = {}
    for name, ip in (("cloud", "10.99.0.2"), ("other", "10.99.0.3")):
        sent = json.loads((out / f"4_iperf_{name}.json").read_text())["end"]["sum_sent"]["bytes"]
        got = counted.get(ip, 0)
        result[ip] = {"iperf3_bytes": sent, "ebpf_bytes": got, "ratio": round(got / sent, 4)}
    return result


def ok_rate(rate: float | None) -> bool:
    return rate is not None and abs(rate - TARGET_MBIT) <= TOLERANCE * TARGET_MBIT


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "results")
    base = mbit(out / "0_baseline.json")
    rate = mbit(out / "1_rate5mbit.json")
    cloud, other = mbit(out / "3_filter_cloud.json"), mbit(out / "3_filter_other.json")
    cut = cut_analysis(out)
    ping_cloud = "0 received" in (out / "3b_ping_cloud.txt").read_text()
    ping_other = " 0% packet loss" in (out / "3b_ping_other.txt").read_text()
    ebpf = ebpf_analysis(out)

    p1 = ok_rate(rate)
    p2 = cut["ping_replies_during_cut"] == 0 and cut["ping_recovery_s"] >= 0
    p3 = (
        ok_rate(cloud)
        and other is not None
        and other > 10 * TARGET_MBIT
        and ping_cloud
        and ping_other
    )
    p4 = all(0.99 <= v["ratio"] <= 1.01 for v in ebpf.values())

    def fmt(x: float | None) -> str:
        return "échec" if x is None else f"{x:.2f} Mbit/s"

    lines = [
        "| Point | Mesure | Fonctionne |",
        "|---|---|---|",
        f"| 0. Référence sans tc | {fmt(base)} | — |",
        f"| 1. netem rate 5mbit | {fmt(rate)} | {'oui' if p1 else 'non'} |",
        f"| 2. Coupure (loss 100 %, {cut['cut_s']} s) | réponses ping pendant la coupure : "
        f"{cut['ping_replies_during_cut']} ; reprise ping {cut['ping_recovery_s']} s, "
        f"reprise TCP {cut['tcp_recovery_s']} s après rétablissement | {'oui' if p2 else 'non'} |",
        f"| 3. Filtre par destination | vers 10.99.0.2 : {fmt(cloud)} ; vers 10.99.0.3 : "
        f"{fmt(other)} ; coupure ciblée : 10.99.0.2 {'coupé' if ping_cloud else 'non coupé'}, "
        f"10.99.0.3 {'joignable' if ping_other else 'perdu'} | {'oui' if p3 else 'non'} |",
        "| 4. eBPF octets par destination | "
        + " ; ".join(
            f"{ip} : {v['ebpf_bytes']} / {v['iperf3_bytes']} octets (×{v['ratio']})"
            for ip, v in ebpf.items()
        )
        + f" | {'oui' if p4 else 'non'} |",
        "",
        f"Débit TCP par seconde pendant l'essai de coupure (Mbit/s) : {cut['tcp_rate_per_s']}",
        "",
    ]
    if p1 and p2 and p3 and p4:
        verdict = "Points 1 à 4 fonctionnent : la partie réseau se développe dans le Codespace."
    elif p1 and p2 and p3:
        verdict = "tc fonctionne, eBPF non : tc dans le Codespace, eBPF sur une vraie VM."
    else:
        verdict = "tc ne fonctionne pas : il faut une VM Linux dès le sprint 1."
    lines.append(f"**Verdict (règle de la fiche)** : {verdict}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

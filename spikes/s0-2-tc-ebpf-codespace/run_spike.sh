#!/usr/bin/env bash
# S0-2 — tc/netem et eBPF dans un Codespace.
# Usage : sudo ./run_spike.sh            (résultats bruts dans results/)
#
# On ne touche JAMAIS à eth0 : couper eth0 couperait le Codespace lui-même.
# On crée à la place un « faux WAN » : un espace de noms réseau (netns) « vidp-cloud »
# relié à la machine par une paire veth. Le côté machine (vidp-edge0) joue la carte
# réseau de l'Edge ; tc s'applique à la sortie de cette interface, comme sur l'Edge réel.
#   machine 10.99.0.1  <── veth ──>  netns vidp-cloud : 10.99.0.2 (« Cloud »), 10.99.0.3 (« autre »)
set -euo pipefail
cd "$(dirname "$0")"

NS=vidp-cloud
DEV=vidp-edge0
PEER=vidp-cloud0
CLOUD=10.99.0.2
OTHER=10.99.0.3
OUT=results
DURATION=10   # durée d'un test iperf3 (s)

log() { printf '%s %s\n' "$(date -u +%H:%M:%S.%3N)" "$*"; }

cleanup() {
  tc qdisc del dev "$DEV" root 2>/dev/null || true
  ip netns pids "$NS" 2>/dev/null | xargs -r kill 2>/dev/null || true
  ip link del "$DEV" 2>/dev/null || true
  ip netns del "$NS" 2>/dev/null || true
}
trap cleanup EXIT

[ "$(id -u)" -eq 0 ] || { echo "À lancer avec sudo" >&2; exit 1; }
cleanup
rm -rf "$OUT" && mkdir -p "$OUT"

log "== Environnement"
{
  echo "date_utc: $(date -u +%Y-%m-%dT%H:%M:%S.%3NZ)"
  echo "git_commit: ${GIT_COMMIT:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}"
  echo "kernel: $(uname -r)"
  echo "virt: $(systemd-detect-virt 2>/dev/null || echo unknown)"
  echo "nproc: $(nproc)"
  echo "tc: $(tc -V)"
  echo "iperf3: $(iperf3 --version | head -1)"
  echo "bpftrace: $(bpftrace --version)"
  echo "btf: $([ -e /sys/kernel/btf/vmlinux ] && echo present || echo absent)"
  echo "capabilities: $(grep CapEff /proc/self/status)"
  echo "unprivileged_bpf_disabled: $(cat /proc/sys/kernel/unprivileged_bpf_disabled)"
} | tee "$OUT/env.txt"

log "== Faux WAN : netns $NS, veth $DEV <-> $PEER"
ip netns add "$NS"
ip link add "$DEV" type veth peer name "$PEER"
ip link set "$PEER" netns "$NS"
ip addr add 10.99.0.1/24 dev "$DEV"
ip link set "$DEV" up
ip netns exec "$NS" ip addr add "$CLOUD/24" dev "$PEER"
ip netns exec "$NS" ip addr add "$OTHER/24" dev "$PEER"
ip netns exec "$NS" ip link set "$PEER" up
ip netns exec "$NS" ip link set lo up
ip netns exec "$NS" iperf3 -s -D
sleep 1

iperf() { # iperf() <destination> <fichier> [options iperf3...]
  local dst="$1" file="$2"; shift 2
  iperf3 -c "$dst" -J "$@" > "$OUT/$file" || true
}

log "== 0. Référence sans tc"
iperf "$CLOUD" 0_baseline.json -t "$DURATION"

log "== 1. Bridage : netem rate 5mbit"
tc qdisc add dev "$DEV" root netem rate 5mbit
tc -s qdisc show dev "$DEV" > "$OUT/1_qdisc.txt"
iperf "$CLOUD" 1_rate5mbit.json -t "$DURATION"
tc qdisc del dev "$DEV" root

log "== 2. Coupure : netem loss 100% pendant 10 s"
# ping toutes les 200 ms pendant 25 s ; coupure de t=5 s à t=15 s.
ping -D -i 0.2 -W 1 -w 25 "$CLOUD" > "$OUT/2_cut_ping.txt" 2>&1 &
PING=$!
# en parallèle, un transfert TCP continu à 5 Mbit/s pour voir la reprise de TCP
iperf "$CLOUD" 2_cut_iperf.json -t 25 -b 5M -i 1 &
IPERF=$!
sleep 5
echo "cut_start_epoch: $(date +%s.%N)" > "$OUT/2_cut_times.txt"
tc qdisc add dev "$DEV" root netem loss 100%
sleep 10
tc qdisc del dev "$DEV" root
echo "cut_end_epoch: $(date +%s.%N)" >> "$OUT/2_cut_times.txt"
wait "$PING" || true
wait "$IPERF" || true

log "== 3. Filtre par destination : 5 Mbit/s vers $CLOUD seulement"
tc qdisc add dev "$DEV" root handle 1: htb default 20
tc class add dev "$DEV" parent 1: classid 1:10 htb rate 5mbit ceil 5mbit
tc class add dev "$DEV" parent 1: classid 1:20 htb rate 10gbit
tc filter add dev "$DEV" parent 1: protocol ip prio 1 u32 match ip dst "$CLOUD/32" flowid 1:10
iperf "$CLOUD" 3_filter_cloud.json -t "$DURATION"
iperf "$OTHER" 3_filter_other.json -t "$DURATION"
log "== 3b. Coupure vers $CLOUD seulement (netem loss 100% sous la classe 1:10)"
tc qdisc add dev "$DEV" parent 1:10 handle 10: netem loss 100%
ping -c 5 -i 0.2 -W 1 "$CLOUD" > "$OUT/3b_ping_cloud.txt" 2>&1 || true
ping -c 5 -i 0.2 -W 1 "$OTHER" > "$OUT/3b_ping_other.txt" 2>&1 || true
tc -s class show dev "$DEV" > "$OUT/3_classes.txt"
tc qdisc del dev "$DEV" root

log "== 4. eBPF : octets TCP envoyés par adresse de destination (bpftrace)"
# tcp_sendmsg(sk, msg, size) : on additionne size par adresse distante du socket.
# Ce sont les octets remis à TCP par les applications (sans en-têtes ni retransmissions).
bpftrace -e '
kprobe:tcp_sendmsg {
  $sk = (struct sock *)arg0;
  $daddr = ntop($sk->__sk_common.skc_daddr);
  @bytes[$daddr] = sum(arg2);
}' > "$OUT/4_bpftrace_raw.txt" 2>&1 &
BPF=$!
sleep 5   # temps de compilation et d'attache de la sonde
iperf "$CLOUD" 4_iperf_cloud.json -n 50M
iperf "$OTHER" 4_iperf_other.json -n 20M
sleep 1
kill -INT "$BPF"
wait "$BPF" || true
# On ne garde que le faux WAN (pas les adresses du Codespace lui-même).
grep -E "^Attaching|10\.99\.0\." "$OUT/4_bpftrace_raw.txt" > "$OUT/4_bpftrace.txt" || true
rm "$OUT/4_bpftrace_raw.txt"

log "== Fin"

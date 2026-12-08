#!/usr/bin/env bash
# S0-1 ter — test temperature=0 pour le brouillon de l'Edge : small, faisceau 1, sans noms
# propres, langue fr/en, VAD, condition_on_previous_text=False. Réglage par défaut contre
# temperature=0, 2 passages alternés, sur C1, C6, C9, même machine.
# Usage : ./run_temperature.sh   (après ./run_all.sh)
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python}"
GIT_COMMIT="$(git rev-parse HEAD)"
git diff --quiet HEAD -- . || GIT_COMMIT="${GIT_COMMIT}-dirty"
export GIT_COMMIT
OUT=results/temperature
mkdir -p "$OUT"
./machine_info.sh "$OUT/machine.txt"
SMALL_REV=536b0662742c02347bc0e980a01041f333bce120   # Systran/faster-whisper-small

for rep in 1 2; do
  # passage 1 : défaut puis 0 ; passage 2 : 0 puis défaut
  if [ "$rep" = 1 ]; then order="default 0"; else order="0 default"; fi
  for v in C1 C6 C9; do
    [ -d "blocks/$v" ] || { echo "blocks/$v absent : lancer d'abord run_all.sh" >&2; exit 1; }
    for t in $order; do
      echo "== passage $rep, $v, temperature=$t"
      "$PYTHON" bench.py --name "small_beam1_nohot_temp${t}_r${rep}" --model small \
        --revision "$SMALL_REV" --beam 1 --hotwords off --temperature "$t" \
        --blocks "blocks/$v" --out "$OUT/$v"
    done
  done
done

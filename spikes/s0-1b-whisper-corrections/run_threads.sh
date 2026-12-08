#!/usr/bin/env bash
# S0-1 bis — small, faisceau 1, sans noms propres, sur C1 : 1 fil puis 2 fils, deux passages
# alternés (1, 2, 1, 2). Mesure le temps réel et le temps CPU par bloc.
# Usage : ./run_threads.sh   (après ./run_all.sh, qui a découpé blocks/C1)
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python}"
[ -d blocks/C1 ] || { echo "blocks/C1 absent : lancer d'abord run_all.sh" >&2; exit 1; }
GIT_COMMIT="$(git rev-parse HEAD)"
git diff --quiet HEAD -- . || GIT_COMMIT="${GIT_COMMIT}-dirty"
export GIT_COMMIT
for rep in 1 2; do
  for t in 1 2; do
    echo "== passage $rep, $t fil(s)"
    "$PYTHON" bench.py --name "small_beam1_nohot_t${t}_r${rep}" --model small --beam 1 \
      --hotwords off --threads "$t" --blocks blocks/C1 --out results/threads/C1
  done
done

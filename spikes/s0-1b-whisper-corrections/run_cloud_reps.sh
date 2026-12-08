#!/usr/bin/env bash
# S0-1 ter, règle Cloud complétée le 2026-12-04 : 5 passages sur C1 pour medium et pour
# large-v3-turbo, alternés (medium, turbo, medium…), même machine, même commit.
# Le passage de run_cloud.sh (results/cloud/C1) a été fait sur une autre machine
# (Xeon 8573C) : il ne compte pas, les 5 passages sont refaits ici.
# Usage : ./run_cloud_reps.sh   (après ./run_all.sh, qui a découpé blocks/)
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python}"
GIT_COMMIT="$(git rev-parse HEAD)"
git diff --quiet HEAD -- . || GIT_COMMIT="${GIT_COMMIT}-dirty"
export GIT_COMMIT
OUT=results/cloud_reps
[ -d blocks/C1 ] || { echo "blocks/C1 absent : lancer d'abord run_all.sh" >&2; exit 1; }
mkdir -p "$OUT"
./machine_info.sh "$OUT/machine.txt"

# nom | dépôt du modèle | révision épinglée (mêmes que run_cloud.sh)
MEDIUM="medium|Systran/faster-whisper-medium|08e178d48790749d25932bbc082711ddcfdfbc4f"
TURBO="large-v3-turbo|dropbox-dash/faster-whisper-large-v3-turbo|0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"

for rep in 1 2 3 4 5; do
  for entry in "$MEDIUM" "$TURBO"; do
    IFS='|' read -r name repo rev <<< "$entry"
    echo "== C1, passage $rep : $name"
    "$PYTHON" bench.py --name "${name}_beam5_r${rep}" --model "$repo" --revision "$rev" \
      --beam 5 --hotwords off --blocks blocks/C1 --out "$OUT/C1"
  done
done

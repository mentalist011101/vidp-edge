#!/usr/bin/env bash
# S0-1 ter — candidats Cloud (medium, large-v3-turbo) sur C1, C6, C9.
# Réglages : int8, faisceau 5, langue choisie entre fr et en, VAD,
# condition_on_previous_text=False, sans noms propres (règle Cloud du README).
# Usage : ./run_cloud.sh   (après ./run_all.sh, qui a découpé blocks/)
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python}"
GIT_COMMIT="$(git rev-parse HEAD)"
git diff --quiet HEAD -- . || GIT_COMMIT="${GIT_COMMIT}-dirty"
export GIT_COMMIT
OUT=results/cloud
mkdir -p "$OUT"
./machine_info.sh "$OUT/machine.txt"

# nom | dépôt du modèle | révision épinglée
MEDIUM="medium|Systran/faster-whisper-medium|08e178d48790749d25932bbc082711ddcfdfbc4f"
TURBO="large-v3-turbo|dropbox-dash/faster-whisper-large-v3-turbo|0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"

i=0
for v in C1 C6 C9; do
  [ -d "blocks/$v" ] || { echo "blocks/$v absent : lancer d'abord run_all.sh" >&2; exit 1; }
  # ordre alterné d'une vidéo à l'autre
  if (( i % 2 == 0 )); then order="$MEDIUM $TURBO"; else order="$TURBO $MEDIUM"; fi
  for entry in $order; do
    IFS='|' read -r name repo rev <<< "$entry"
    echo "== $v : $name"
    "$PYTHON" bench.py --name "${name}_beam5" --model "$repo" --revision "$rev" --beam 5 \
      --hotwords off --blocks "blocks/$v" --out "$OUT/$v"
  done
  i=$((i + 1))
done

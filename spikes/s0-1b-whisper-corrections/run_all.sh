#!/usr/bin/env bash
# S0-1 bis — Mesure les 7 configurations sur chaque vidéo, une par processus.
# Usage : ./run_all.sh ~/videos/C1-*.mp4 ~/videos/C6-*.MOV ~/videos/C9-*.mov
# Prérequis : ./convert_smallfr.sh (modèle français converti dans models/).
set -euo pipefail

[ "$#" -ge 1 ] || { echo "Donner au moins un fichier vidéo" >&2; exit 1; }
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python}"
SMALLFR="models/smallfr-ct2-int8"
[ -f "$SMALLFR/model.bin" ] || { echo "Lancer d'abord ./convert_smallfr.sh" >&2; exit 1; }
GIT_COMMIT="$(git rev-parse HEAD)"
git diff --quiet HEAD -- . || GIT_COMMIT="${GIT_COMMIT}-dirty"
export GIT_COMMIT

# nom | modèle | faisceau | noms propres
CONFIGS="
base_beam1|base|1|on
base_beam5|base|5|on
small_beam1|small|1|on
small_beam5|small|5|on
smallfr_beam1|$SMALLFR|1|on
smallfr_beam5|$SMALLFR|5|on
small_beam1_nohot|small|1|off
"

mkdir -p results
: > results/videos.txt
{
  echo "git_commit: $GIT_COMMIT"
  echo "date_utc: $(date -u +%Y-%m-%dT%H:%M:%S.%3NZ)"
  echo "nproc: $(nproc)"
  lscpu | grep -E "Model name"
  free -b | head -2
  ffmpeg -version | head -1
  echo "smallfr: $(cat "$SMALLFR/SOURCE") ; $(cat "$SMALLFR/model.bin.sha256")"
} > results/machine.txt

for src in "$@"; do
  id="$(basename "$src" | cut -d- -f1)"
  echo "== $id : découpage en blocs de 30 s, 16 kHz mono"
  rm -rf "blocks/$id" && mkdir -p "blocks/$id"
  ffmpeg -loglevel error -i "$src" -vn -ac 1 -ar 16000 -c:a pcm_s16le \
    -f segment -segment_time 30 "blocks/$id/block_%03d.wav"
  echo "$id $(sha256sum "$src" | cut -d' ' -f1) $(ls "blocks/$id" | wc -l) blocs" >> results/videos.txt
  for line in $CONFIGS; do
    IFS='|' read -r name model beam hot <<< "$line"
    echo "== $id : $name"
    "$PYTHON" bench.py --name "$name" --model "$model" --beam "$beam" --hotwords "$hot" \
      --blocks "blocks/$id" --out "results/$id"
  done
done

echo "== Résumé"
"$PYTHON" summarize.py --results results --references references | tee results/summary.md

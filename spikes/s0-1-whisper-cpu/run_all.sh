#!/usr/bin/env bash
# S0-1 — Prépare l'audio puis mesure toutes les configurations, une par processus.
# Usage : ./run_all.sh ~/videos/C1-*.mp4 ~/videos/C6-*.MOV ~/videos/C9-*.mov
# L'identifiant d'une vidéo est la partie de son nom avant le premier tiret (C1, C6, C9).
set -euo pipefail

[ "$#" -ge 1 ] || { echo "Donner au moins un fichier vidéo ou audio de test" >&2; exit 1; }
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python}"
GIT_COMMIT="$(git rev-parse HEAD)"
export GIT_COMMIT
if ! git diff --quiet HEAD -- .; then
  echo "Attention : le dossier du spike a des modifications non commitées." >&2
  GIT_COMMIT="${GIT_COMMIT}-dirty"
fi

echo "== Machine"
nproc
lscpu | grep -E "Model name|^CPU\(s\)"
free -h | head -2

mkdir -p results
: > results/videos.txt
{
  echo "git_commit: $GIT_COMMIT"
  echo "date_utc: $(date -u +%Y-%m-%dT%H:%M:%S.%3NZ)"
  echo "nproc: $(nproc)"
  lscpu | grep -E "Model name"
  free -b | head -2
  ffmpeg -version | head -1
} > results/machine.txt

for src in "$@"; do
  id="$(basename "$src" | cut -d- -f1)"
  echo "== $id : découpage en blocs de 30 s, 16 kHz mono"
  rm -rf "blocks/$id" && mkdir -p "blocks/$id"
  ffmpeg -loglevel error -i "$src" -vn -ac 1 -ar 16000 -c:a pcm_s16le \
    -f segment -segment_time 30 "blocks/$id/block_%03d.wav"
  echo "$id $(sha256sum "$src" | cut -d' ' -f1) $(ls "blocks/$id" | wc -l) blocs" \
    >> results/videos.txt
  for model in base small; do
    for beam in 1 5; do
      echo "== $id : $model, beam $beam"
      "$PYTHON" bench.py --model "$model" --beam "$beam" --blocks "blocks/$id" --out "results/$id"
    done
  done
done

echo "== Résumé"
"$PYTHON" summarize.py --results results --references references | tee results/summary.md

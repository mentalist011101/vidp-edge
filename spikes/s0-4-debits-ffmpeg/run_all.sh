#!/usr/bin/env bash
# S0-4 — Débits réels du 360p et du 480p avec la commande ffmpeg de D7.
# Usage : ./run_all.sh ~/videos/C1-*.mp4 ~/videos/C6-*.MOV
#
# Pour chaque vidéo, chaque préréglage x264 et chaque répétition : UNE commande ffmpeg
# (un décodage, deux sorties 360p et 480p par le petit côté), image clé toutes les 2 s
# imposée en temps, débit plafonné, segments HLS de 6 s. On mesure le temps CPU
# (utilisateur + système) avec /usr/bin/time, et on garde la taille de chaque segment.
# Les segments eux-mêmes ne sont pas versionnés ; seules leurs tailles le sont.
set -euo pipefail

[ "$#" -ge 1 ] || { echo "Donner au moins une vidéo" >&2; exit 1; }
cd "$(dirname "$0")"

PRESETS="${PRESETS:-veryfast faster medium}"
REPS="${REPS:-3}"
CAP360="${CAP360:-800}"     # plafond vidéo 360p, kbit/s (hypothèse de D4)
CAP480="${CAP480:-1500}"    # plafond vidéo 480p, kbit/s (hypothèse de D4)
CRF="${CRF:-23}"            # qualité visée sous le plafond (débit plafonné, D7)
AUDIO_K="${AUDIO_K:-96}"    # audio AAC par sortie, kbit/s
WORK="${WORK:-$HOME/s0-4-work}"

mkdir -p results
{
  echo "git_commit: $(git rev-parse HEAD)"
  echo "date_utc: $(date -u +%Y-%m-%dT%H:%M:%S.%3NZ)"
  echo "nproc: $(nproc)"
  lscpu | grep -E "Model name"
  ffmpeg -version | head -1
  echo "presets: $PRESETS ; reps: $REPS ; cap360: ${CAP360}k ; cap480: ${CAP480}k ; crf: $CRF ; audio: ${AUDIO_K}k"
} > results/machine.txt
: > results/videos.txt

# Petit côté à N pixels, quelle que soit l'orientation (vidéos de téléphone verticales).
scale() { echo "scale='if(gt(iw,ih),-2,$1)':'if(gt(iw,ih),$1,-2)'"; }

for src in "$@"; do
  id="$(basename "$src" | cut -d- -f1)"
  dur="$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$src")"
  echo "$id $(sha256sum "$src" | cut -d' ' -f1) ${dur}s" >> results/videos.txt
  for rep in $(seq 1 "$REPS"); do
    for preset in $PRESETS; do   # préréglages alternés à chaque répétition (D10)
      run="$id/$preset/r$rep"
      out="$WORK/$run"
      rm -rf "$out" && mkdir -p "$out/360p" "$out/480p" "results/$run"
      echo "== $run"
      enc() { # enc <plafond> <dossier>
        echo -c:v libx264 -preset "$preset" -crf "$CRF" -maxrate "$1k" -bufsize "$(( $1 * 2 ))k" \
          -force_key_frames "expr:gte(t,n_forced*2)" -sc_threshold 0 \
          -c:a aac -b:a "${AUDIO_K}k" -ac 2 \
          -f hls -hls_time 6 -hls_playlist_type vod \
          -hls_segment_filename "$out/$2/seg_%03d.ts" "$out/$2/index.m3u8"
      }
      # shellcheck disable=SC2046
      /usr/bin/time -f "%e %U %S %M" -o "results/$run/time.txt" \
        ffmpeg -loglevel error -y -i "$src" \
          -filter_complex "[0:v]split=2[a][b];[a]$(scale 360)[v360];[b]$(scale 480)[v480]" \
          -map "[v360]" -map 0:a $(enc "$CAP360" 360p) \
          -map "[v480]" -map 0:a $(enc "$CAP480" 480p)
      for r in 360p 480p; do
        # taille de chaque segment (octets) + durée annoncée dans la liste
        paste <(grep -o '^#EXTINF:[0-9.]*' "$out/$r/index.m3u8" | cut -d: -f2) \
              <(grep -v '^#' "$out/$r/index.m3u8" | xargs -I{} stat -c %s "$out/$r/{}") \
          > "results/$run/segments_$r.tsv"
        # octets vidéo seuls par segment (sans audio ni enveloppe MPEG-TS)
        for f in "$out/$r"/seg_*.ts; do
          ffprobe -v error -select_streams v:0 -show_entries packet=size -of csv=p=0 "$f" \
            | awk '{s+=$1} END {print s}'
        done > "results/$run/video_bytes_$r.txt"
        ffprobe -v error -select_streams v:0 -show_entries stream=width,height \
          -of csv=p=0 "$out/$r/seg_000.ts" > "results/$run/resolution_$r.txt"
      done
    done
  done
done

echo "== Résumé"
python summarize.py results | tee results/summary.md

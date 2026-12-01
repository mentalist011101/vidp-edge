#!/usr/bin/env bash
# S0-3 — Produit 10 segments HLS de 6 s en 360p et en 480p d'une même vidéo.
# Usage : ./make_segments.sh ~/videos/C1-webcam-piece-calme.mp4
#
# Une seule commande ffmpeg (un décodage, deux sorties), image clé toutes les 2 s imposée
# en temps, débit plafonné : la forme décidée en D7. Les réglages fins (préréglage,
# plafonds) sont l'objet de S0-4 ; ici on prend des valeurs raisonnables.
# Segments MPEG-TS : même ligne de temps dans les deux résolutions (même décodage).
set -euo pipefail
SRC="${1:?Donner la vidéo source}"
cd "$(dirname "$0")"
rm -rf media && mkdir -p media/360p media/480p

x264() { # x264 <plafond kbit/s>
  echo -c:v libx264 -preset veryfast -profile:v main -b:v "$1k" -maxrate "$1k" \
    -bufsize "$(( $1 * 2 ))k" -force_key_frames "expr:gte(t,n_forced*2)" -sc_threshold 0 \
    -c:a aac -b:a 96k -ac 2
}
hls() { # hls <dossier>
  echo -f hls -hls_time 6 -hls_playlist_type vod -hls_segment_filename "media/$1/seg_%02d.ts"
}

# shellcheck disable=SC2046
ffmpeg -loglevel error -y -t 59.9 -i "$SRC" \
  -filter_complex "[0:v]split=2[a][b];[a]scale=-2:360[v360];[b]scale=-2:480[v480]" \
  -map "[v360]" -map 0:a $(x264 800) $(hls 360p) media/360p/index.m3u8 \
  -map "[v480]" -map 0:a $(x264 1500) $(hls 480p) media/480p/index.m3u8

for r in 360p 480p; do
  echo "$r : $(ls media/$r/*.ts | wc -l) segments"
done
sha256sum "$SRC" > media/source.sha256

#!/usr/bin/env bash
# Prépare une vidéo pour la caméra simulée (B1, S1-1 ; contrat F1, décision S1-a).
#
#   camera/preparer_source.sh ENTREE SORTIE.mp4
#
# Convertit une fois, à l'avance, une vidéo quelconque (par exemple C6 : téléphone, HEVC 1080p)
# en ce qu'émettrait une caméra IP (hypothèse déclarée de S1-a) :
# - H.264 (profil high, yuv420p), sans images B, une image clé toutes les 2 s ;
# - petit côté ≤ 720 pixels (jamais agrandi), rotation du téléphone appliquée ;
# - ≤ 30 images/s, cadence constante ;
# - son AAC 48 kHz stéréo s'il y en a un (une vidéo sans son reste sans son).
# La vidéo passe ensuite sans réencodage dans la caméra (diffuser.sh : -c copy).
#
# Conversion hors temps réel, faite une seule fois : réglage lent pour une bonne qualité.
# Le fichier est écrit en .tmp puis renommé. Affiche les empreintes SHA-256 de l'entrée et de
# la sortie ; le même ffmpeg sur la même entrée donne le même fichier, sur toute machine :
# l'encodeur travaille toujours avec FILS_X264 fils (x264 donne un fichier différent selon le
# nombre de fils, que ffmpeg choisit sinon d'après le nombre de cœurs).
set -euo pipefail

if [ $# -ne 2 ]; then
    echo "usage : $0 ENTREE SORTIE.mp4" >&2
    exit 2
fi
entree="$1"
sortie="$2"
[ -f "$entree" ] || { echo "entrée introuvable : $entree" >&2; exit 1; }

IMAGE_CLE_S=2
IMAGES_S_MAX=30
COTE_MAX=720
FILS_X264=4

# Petit côté ramené à 720 au plus, l'autre proportionnel et pair ; vertical ou horizontal.
echelle="scale=w='if(gte(iw,ih),-2,min(${COTE_MAX},iw))':h='if(gte(iw,ih),min(${COTE_MAX},ih),-2)'"

tmp="${sortie}.tmp"
trap 'rm -f "$tmp"' EXIT

ffmpeg -nostdin -hide_banner -loglevel error -y -i "$entree" \
    -map 0:v:0 -map '0:a:0?' \
    -vf "$echelle,format=yuv420p" -fpsmax "$IMAGES_S_MAX" -fps_mode cfr \
    -c:v libx264 -preset slow -crf 20 -profile:v high -bf 0 -threads "$FILS_X264" \
    -force_key_frames "expr:gte(t,n_forced*${IMAGE_CLE_S})" -sc_threshold 0 \
    -c:a aac -b:a 128k -ar 48000 -ac 2 \
    -map_metadata -1 -map_chapters -1 -movflags +faststart -fflags +bitexact \
    -f mp4 "$tmp"
mv "$tmp" "$sortie"
trap - EXIT

ffprobe -v error -select_streams v:0 \
    -show_entries stream=codec_name,width,height,avg_frame_rate -of compact=p=0 "$sortie"
sha256sum "$entree" "$sortie"

#!/bin/sh
# Rediffusion d'une vidéo comme une caméra IP (B1, S1-1 ; contrat F1).
#
# Lancé par MediaMTX (runOnInit) pour chaque chemin, avec MTX_PATH (cam1, cam2…) et RTSP_PORT.
# - Vidéo : $CAMERA_VIDEOS_DIR/<chemin>.mp4, déjà en H.264 ≤ 720p (voir preparer_source.sh).
#   Absente : une mire de 60 s (image et son de test) est fabriquée dans /tmp et diffusée à la
#   place, pour que le Compose marche sans nos vidéos (qui restent hors Git).
# - Lecture à vitesse réelle (-re), sans réencodage (-c copy), publiée en RTSP par TCP.
# - CAMERA_BOUCLE=1 (défaut) : en boucle sans fin. CAMERA_BOUCLE=0 : une seule lecture, puis
#   plus rien (fin du flux pour un essai de bout en bout qui se termine).
set -eu

videos="${CAMERA_VIDEOS_DIR:-/videos}"
boucle="${CAMERA_BOUCLE:-1}"
fichier="$videos/$MTX_PATH.mp4"

if [ ! -f "$fichier" ]; then
    fichier="/tmp/mire-$MTX_PATH.mp4"
    if [ ! -f "$fichier" ]; then
        echo "camera: $videos/$MTX_PATH.mp4 absente, diffusion d'une mire" >&2
        # Mêmes caractéristiques qu'une source préparée : H.264 720p 30 i/s, image clé toutes
        # les 2 s, son AAC. Écrite en .tmp puis renommée : jamais de fichier à moitié écrit.
        ffmpeg -nostdin -hide_banner -loglevel error -y \
            -f lavfi -i "testsrc2=size=1280x720:rate=30:duration=60" \
            -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=60" \
            -c:v libx264 -preset veryfast -pix_fmt yuv420p -g 60 -keyint_min 60 -bf 0 \
            -c:a aac -b:a 96k -f mp4 "$fichier.tmp"
        mv "$fichier.tmp" "$fichier"
    fi
fi

if [ "$boucle" = "1" ]; then
    exec ffmpeg -nostdin -hide_banner -loglevel warning \
        -re -stream_loop -1 -i "$fichier" -c copy \
        -f rtsp -rtsp_transport tcp "rtsp://127.0.0.1:$RTSP_PORT/$MTX_PATH"
fi

ffmpeg -nostdin -hide_banner -loglevel warning \
    -re -i "$fichier" -c copy \
    -f rtsp -rtsp_transport tcp "rtsp://127.0.0.1:$RTSP_PORT/$MTX_PATH"
echo "camera: fin de $fichier (CAMERA_BOUCLE=0), le flux $MTX_PATH ne reprendra pas" >&2
# Ne pas rendre la main : MediaMTX relancerait la diffusion (runOnInitRestart).
while :; do sleep 3600; done

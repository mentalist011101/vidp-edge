#!/bin/sh
# Blocs audio de la mesure S3-0 : le texte de lecture des vidéos de test, lu par espeak-ng
# (français, 140 mots/min), en WAV 16 kHz mono, découpé en blocs de 30 s ; on garde les 6
# premiers blocs pleins. Usage : fabriquer_blocs.sh <dossier de sortie>
set -eu
sortie="$1"
ici=$(cd "$(dirname "$0")" && pwd)
texte="$ici/../../donnees/texte/texte-lecture.md"
travail=$(mktemp -d)
trap 'rm -rf "$travail"' EXIT

# Texte brut : sans les balises HTML ni les titres Markdown.
sed -e 's/<[^>]*>//g' -e '/^#/d' "$texte" | tr -s ' \n' ' ' > "$travail/texte.txt"
espeak-ng -v fr -s 140 -f "$travail/texte.txt" -w "$travail/voix.wav"
mkdir -p "$sortie"
ffmpeg -nostdin -loglevel error -y -i "$travail/voix.wav" -ac 1 -ar 16000 -c:a pcm_s16le \
    -f segment -segment_time 30 "$travail/blk_%06d.wav"
for n in 0 1 2 3 4 5; do
    bloc="$travail/$(printf 'blk_%06d.wav' "$n")"
    duree=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$bloc")
    # Bloc plein : 30 s à 0,1 s près (le dernier bloc de la voix est plus court).
    awk -v d="$duree" 'BEGIN { exit !(d > 29.9) }' || { echo "bloc $n trop court : $duree s" >&2; exit 1; }
    cp "$bloc" "$sortie/"
done
sha256sum "$sortie"/blk_*.wav

#!/usr/bin/env bash
# Cas limites du son (B7, S1-7 ; D1 bis) fabriqués par ffmpeg à partir de nos vidéos.
#
#   donnees/cas-test/fabriquer_cas_test.sh DOSSIER_SORTIE C1.mp4 C6.MOV C9.mov
#
# Pour chaque source <nom>.<ext>, trois fichiers dans DOSSIER_SORTIE (hors Git) :
# - <nom>-sans-son.mp4 : la vidéo seule, recopiée sans réencodage ; aucune piste son.
# - <nom>-silences.mp4 : SILENCE_S secondes de silence insérées à chaque position de SILENCES
#   (secondes du fichier source), image figée pendant le silence. Rien n'est retiré : le texte
#   prononcé est le même que dans la source, la référence du WER reste valable.
# - <nom>-bruit.mp4 : bruit rose ajouté au son, BRUIT_SNR_DB décibels sous le niveau moyen de
#   la piste ; vidéo recopiée sans réencodage.
# Puis un tableau Markdown des empreintes SHA-256 (sources et fichiers produits), à coller
# dans donnees/videos/empreinte-sha-256.md.
#
# Reproductible : bruit tiré avec une graine fixe, x264 avec un nombre de fils fixe ; la même
# version de ffmpeg sur les mêmes sources donne les mêmes fichiers, sur toute machine.
set -euo pipefail

# Réglages (variables d'environnement). Défauts choisis pour nos vidéos de ~3 min :
# 60 s de silence couvrent toujours au moins un bloc audio de 30 s entier, où que tombe le
# découpage de l'Edge (qui dépend du moment où il commence à lire la caméra).
SILENCES="${SILENCES:-30 120}"
SILENCE_S="${SILENCE_S:-60}"
BRUIT_SNR_DB="${BRUIT_SNR_DB:-10}"
BRUIT_GRAINE=20261215
FILS_X264=4

if [ $# -lt 2 ]; then
    echo "usage : $0 DOSSIER_SORTIE SOURCE..." >&2
    exit 2
fi
sortie="$1"
shift
mkdir -p "$sortie"

# Écrit avec ffmpeg dans <fichier>.tmp, puis renomme : jamais de fichier à moitié écrit.
produire() {
    local fichier="$1"
    shift
    ffmpeg -nostdin -hide_banner -loglevel error -y "$@" \
        -map_metadata -1 -map_chapters -1 -movflags +faststart -fflags +bitexact \
        -f mp4 "$fichier.tmp"
    mv "$fichier.tmp" "$fichier"
}

duree_s() {
    ffprobe -v error -show_entries format=duration -of csv=p=0 "$1"
}

a_du_son() {
    [ -n "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$1")" ]
}

# Niveau moyen de la première piste son, en dB (filtre volumedetect).
niveau_moyen_db() {
    ffmpeg -nostdin -hide_banner -i "$1" -map 0:a:0 -af volumedetect -f null - 2>&1 \
        | sed -n 's/.*mean_volume: \(-\?[0-9.]*\) dB.*/\1/p'
}

sans_son() {
    produire "$2" -i "$1" -map 0:v:0 -c copy
}

silences() {
    local source="$1" cible="$2" duree position precedente=0 filtre="" i=0 morceaux=""
    duree="$(duree_s "$source")"
    for position in $SILENCES; do
        if ! awk -v p="$position" -v q="$precedente" -v d="$duree" 'BEGIN { exit !(p > q && p < d) }'; then
            echo "SILENCES : $position s hors de la vidéo ($duree s) ou pas croissant" >&2
            return 1
        fi
        # Morceau [precedente, position[ suivi de SILENCE_S secondes : image figée et silence.
        filtre+="[0:v]trim=start=$precedente:end=$position,setpts=PTS-STARTPTS,"
        filtre+="tpad=stop_mode=clone:stop_duration=$SILENCE_S[v$i];"
        filtre+="[0:a]atrim=start=$precedente:end=$position,asetpts=PTS-STARTPTS,"
        filtre+="apad=pad_dur=$SILENCE_S[a$i];"
        morceaux+="[v$i][a$i]"
        precedente="$position"
        i=$((i + 1))
    done
    filtre+="[0:v]trim=start=$precedente,setpts=PTS-STARTPTS[v$i];"
    filtre+="[0:a]atrim=start=$precedente,asetpts=PTS-STARTPTS[a$i];"
    filtre+="$morceaux[v$i][a$i]concat=n=$((i + 1)):v=1:a=1[v][a]"
    produire "$cible" -i "$source" -filter_complex "$filtre" -map "[v]" -map "[a]" \
        -c:v libx264 -preset medium -crf 18 -pix_fmt yuv420p -threads "$FILS_X264" \
        -c:a aac -b:a 192k
}

bruit() {
    local source="$1" cible="$2" parole frequence gain
    parole="$(niveau_moyen_db "$source")"
    frequence="$(ffprobe -v error -select_streams a:0 -show_entries stream=sample_rate \
        -of csv=p=0 "$source")"
    # Niveau du bruit seul (même graine, donc même bruit), pour régler son gain exactement.
    local bruit_seul
    bruit_seul="$(ffmpeg -nostdin -hide_banner -f lavfi \
        -i "anoisesrc=color=pink:seed=$BRUIT_GRAINE:sample_rate=$frequence:duration=30" \
        -af volumedetect -f null - 2>&1 | sed -n 's/.*mean_volume: \(-\?[0-9.]*\) dB.*/\1/p')"
    gain="$(awk -v p="$parole" -v b="$bruit_seul" -v s="$BRUIT_SNR_DB" \
        'BEGIN { printf "%.2f", p - s - b }')"
    produire "$cible" -i "$source" \
        -f lavfi -i "anoisesrc=color=pink:seed=$BRUIT_GRAINE:sample_rate=$frequence" \
        -filter_complex "[1:a]volume=${gain}dB[b];[0:a:0][b]amix=inputs=2:duration=first:normalize=0[a]" \
        -map 0:v:0 -map "[a]" -c:v copy -c:a aac -b:a 192k
    echo "bruit : $(basename "$source") parole ${parole} dB, bruit ${BRUIT_SNR_DB} dB dessous" >&2
}

lignes=()
for source in "$@"; do
    [ -f "$source" ] || { echo "source introuvable : $source" >&2; exit 1; }
    a_du_son "$source" || { echo "$source n'a pas de son : rien à fabriquer" >&2; exit 1; }
    nom="$(basename "${source%.*}")"
    echo "== $nom" >&2
    sans_son "$source" "$sortie/$nom-sans-son.mp4"
    silences "$source" "$sortie/$nom-silences.mp4"
    bruit "$source" "$sortie/$nom-bruit.mp4"
    lignes+=("source|$(basename "$source")|$(sha256sum "$source" | cut -d' ' -f1)")
    for cas in sans-son silences bruit; do
        f="$sortie/$nom-$cas.mp4"
        lignes+=("$cas|$(basename "$f")|$(sha256sum "$f" | cut -d' ' -f1)")
    done
done

echo
echo "Cas de test fabriqués le $(date -u +%Y-%m-%d) avec $(ffmpeg -version | head -1 | cut -d' ' -f1-3) ;"
echo "SILENCES=\"$SILENCES\" SILENCE_S=$SILENCE_S BRUIT_SNR_DB=$BRUIT_SNR_DB."
echo
echo "|Cas|Fichier|SHA-256|"
echo "|---|-------|-------|"
printf '|%s|\n' "${lignes[@]}"

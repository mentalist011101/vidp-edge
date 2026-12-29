#!/usr/bin/env bash
# Pic d'espace disque occupé par le déploiement (#256) : toutes les 5 s, somme des blocs occupés
# (du) par les chemins donnés (disques des VM, image Ubuntu, cache du poste de contrôle). Garde
# le plus grand total et sa décomposition dans le fichier de sortie, réécrit à chaque nouveau
# maximum. Tourne jusqu'à être arrêté (en arrière-plan pendant le job « VM » de la CI).
#
#   deploy/terraform/suivre_disque.sh <fichier de sortie> <chemin>...
#
# Le fichier contient « pic_octets=<total> », puis une ligne « <octets> <chemin> » par chemin.
# Un chemin encore absent compte pour 0.
set -uo pipefail

sortie=${1:?fichier de sortie}
shift
[ "$#" -gt 0 ] || { echo "au moins un chemin à suivre" >&2; exit 2; }
intervalle=${VIDP_SUIVI_INTERVALLE:-5}

# Les disques des VM appartiennent à libvirt : du par sudo quand il est disponible sans mot de passe.
du_cmd=(du -s -B1)
if [ "$(id -u)" != 0 ] && sudo -n true 2>/dev/null; then du_cmd=(sudo -n du -s -B1); fi

pic=-1
while true; do
  total=0
  detail=""
  for chemin in "$@"; do
    octets=0
    if [ -e "$chemin" ]; then
      octets=$("${du_cmd[@]}" "$chemin" 2>/dev/null | tail -1 | cut -f1)
      octets=${octets:-0}
    fi
    total=$((total + octets))
    detail+="$octets $chemin"$'\n'
  done
  if [ "$total" -gt "$pic" ]; then
    pic=$total
    tmp=$(mktemp "$sortie.XXXXXX")
    { echo "pic_octets=$pic"; printf '%s' "$detail"; } > "$tmp"
    mv "$tmp" "$sortie"
  fi
  [ -n "${VIDP_SUIVI_UNE_FOIS:-}" ] && exit 0
  sleep "$intervalle"
done

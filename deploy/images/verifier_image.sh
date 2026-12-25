#!/usr/bin/env bash
# Vérifie une image avant son déploiement (S5-3, D9) : elle doit être désignée par son
# empreinte (@sha256:…) et signée par cosign depuis la CI de ce dépôt (workflow « Images »,
# branche main). Sinon elle est refusée (code 1) : le déploiement s'arrête.
#
#   verifier_image.sh [options] ghcr.io/mentalist011101/vidp-edge/cloud@sha256:…
#   verifier_image.sh --local DOSSIER --racine trusted_root.json   # hors ligne (démo, D12)
#
# Options :
#   --local DOSSIER   image enregistrée par `cosign save` (copie sans registre, hors ligne)
#   --racine FICHIER  racine de confiance Sigstore (trusted_root.json) : vérification sans
#                     réseau, à partir du certificat et de la preuve du journal Rekor
#                     enregistrés avec la signature
#   --sbom            exige aussi l'attestation SBOM (CycloneDX) signée
#   --registre-http   registre en HTTP (registre local des tests seulement)
#   --cache DOSSIER   résultat des vérifications réussies (#254) : une image déjà vérifiée,
#                     pour la même identité, le même émetteur et les mêmes exigences, est
#                     acceptée sans réseau. L'empreinte désigne un contenu qui ne change pas :
#                     une vérification réussie le reste. Sans Internet, une image jamais
#                     vérifiée est refusée.
#
# Variables d'environnement :
#   VIDP_COSIGN_IDENTITE  identité attendue du signataire (défaut : le workflow Images sur main)
#   VIDP_COSIGN_EMETTEUR  émetteur OIDC attendu (défaut : GitHub Actions)
#   COSIGN                binaire cosign (défaut : cosign)
#
# Sortie : la référence vérifiée sur la sortie standard (code 0) ; la raison du refus sur la
# sortie d'erreur (code 1) ; 2 pour un appel incorrect.
set -euo pipefail

IDENTITE="${VIDP_COSIGN_IDENTITE:-https://github.com/mentalist011101/vidp-edge/.github/workflows/images.yml@refs/heads/main}"
EMETTEUR="${VIDP_COSIGN_EMETTEUR:-https://token.actions.githubusercontent.com}"
COSIGN="${COSIGN:-cosign}"

usage() {
  sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

refuser() {
  echo "REFUSÉE : $1" >&2
  exit 1
}

local_dir=""
racine=""
sbom=0
cache=""
options_registre=()
while [ $# -gt 0 ]; do
  case "$1" in
    --local) local_dir="${2:?--local demande un dossier}"; shift 2 ;;
    --racine) racine="${2:?--racine demande un fichier}"; shift 2 ;;
    --sbom) sbom=1; shift ;;
    --registre-http) options_registre=(--allow-http-registry --allow-insecure-registry); shift ;;
    --cache) cache="${2:?--cache demande un dossier}"; shift 2 ;;
    -h|--help) usage ;;
    -*) echo "option inconnue : $1" >&2; usage ;;
    *) break ;;
  esac
done

options=(--certificate-identity "$IDENTITE" --certificate-oidc-issuer "$EMETTEUR")
if [ -n "$racine" ]; then
  [ -f "$racine" ] || refuser "racine de confiance introuvable : $racine"
  options+=(--trusted-root "$racine")
fi

if [ -n "$local_dir" ]; then
  [ $# -eq 0 ] || usage
  [ -d "$local_dir" ] || refuser "dossier introuvable : $local_dir"
  cible="$local_dir"
  options+=(--local-image)
else
  [ $# -eq 1 ] || usage
  cible="$1"
  # Une étiquette peut être déplacée vers une autre image : seule l'empreinte désigne une
  # image précise (D9, « image piégée »).
  [[ "$cible" =~ @sha256:[0-9a-f]{64}$ ]] || refuser "$cible n'est pas désignée par son empreinte (@sha256:…)"
  options+=("${options_registre[@]}")
fi

# Ce qui a été vérifié : une ligne par champ, comparée telle quelle.
enregistrement=""
if [ -n "$cache" ] && [ -z "$local_dir" ]; then
  fiche="$cache/${cible##*@sha256:}.verifiee"
  attendu=$(printf 'reference=%s\nidentite=%s\nemetteur=%s\nsbom=%s\n' "$cible" "$IDENTITE" "$EMETTEUR" "$sbom")
  if [ -f "$fiche" ] && [ "$(grep -v '^verifiee_le=' "$fiche")" = "$attendu" ]; then
    echo "déjà vérifiée le $(sed -n 's/^verifiee_le=//p' "$fiche") (cache) : $cible" >&2
    echo "$cible"
    exit 0
  fi
  enregistrement="$attendu"
fi

if ! journal=$("$COSIGN" verify "${options[@]}" "$cible" 2>&1 >/dev/null); then
  echo "$journal" >&2
  refuser "$cible : pas de signature valide de $IDENTITE"
fi
if [ "$sbom" -eq 1 ]; then
  if ! journal=$("$COSIGN" verify-attestation --type cyclonedx "${options[@]}" "$cible" 2>&1 >/dev/null); then
    echo "$journal" >&2
    refuser "$cible : pas d'attestation SBOM signée par $IDENTITE"
  fi
fi
if [ -n "$enregistrement" ]; then
  # Écriture dans un fichier temporaire puis renommage : jamais de fiche à moitié écrite.
  mkdir -p "$cache"
  temporaire=$(mktemp "$cache/.fiche.XXXXXX")
  { echo "$enregistrement"; echo "verifiee_le=$(date -u +%Y-%m-%dT%H:%M:%SZ)"; } > "$temporaire"
  mv "$temporaire" "$fiche"
fi
echo "$cible"

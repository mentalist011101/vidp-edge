#!/usr/bin/env bash
# Autorité de certification et certificats du mTLS Edge ↔ Cloud (S5-1, D9).
#
#   pki.sh ca      <dossier>                    CA : ca.key, ca.crt
#   pki.sh serveur <dossier> <nom> <SAN>...     certificat serveur (Nginx du Cloud), SAN du type
#                                               IP:10.0.0.5 ou DNS:cloud
#   pki.sh client  <dossier> <nœud>             certificat client d'un Edge, CN = nom du nœud
#
# Idempotent : un fichier déjà présent n'est pas refait (relancer le déploiement ne change pas les
# certificats). Clés EC P-256, signatures SHA-256 ; clés privées en 0600. Lancé par le rôle
# Ansible `pki` sur la machine de contrôle ; la clé de la CA est ensuite chiffrée par Ansible Vault.
set -euo pipefail

JOURS_CA=${PKI_JOURS_CA:-1825}        # 5 ans : la durée du projet et des redéploiements
JOURS_FEUILLE=${PKI_JOURS_FEUILLE:-397}  # 13 mois

erreur() { echo "pki.sh : $*" >&2; exit 2; }

nouvelle_cle() {  # <fichier>
  (umask 077 && openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1" 2>/dev/null)
}

signer() {  # <dossier> <nom> <sujet> <extensions>
  local d=$1 nom=$2 sujet=$3 ext=$4
  if [[ -s $d/$nom.crt && -s $d/$nom.key ]]; then
    echo "$nom : déjà présent"
    return
  fi
  [[ -s $d/ca.key && -s $d/ca.crt ]] || erreur "CA absente dans $d (pki.sh ca $d)"
  nouvelle_cle "$d/$nom.key"
  openssl req -new -key "$d/$nom.key" -subj "$sujet" -out "$d/$nom.csr" 2>/dev/null
  openssl x509 -req -in "$d/$nom.csr" -CA "$d/ca.crt" -CAkey "$d/ca.key" -CAcreateserial \
    -days "$JOURS_FEUILLE" -sha256 -extfile <(printf '%b' "$ext") -out "$d/$nom.crt" 2>/dev/null
  rm -f "$d/$nom.csr"
  echo "$nom : créé"
}

[[ $# -ge 2 ]] || erreur "usage : pki.sh ca|serveur|client <dossier> ..."
commande=$1 dossier=$2
shift 2
mkdir -p "$dossier"

case $commande in
  ca)
    if [[ -s $dossier/ca.crt && -s $dossier/ca.key ]]; then echo "ca : déjà présente"; exit 0; fi
    nouvelle_cle "$dossier/ca.key"
    openssl req -x509 -new -key "$dossier/ca.key" -sha256 -days "$JOURS_CA" \
      -subj "/O=VidP-Edge/CN=VidP-Edge CA" \
      -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
      -addext "keyUsage=critical,keyCertSign,cRLSign" -out "$dossier/ca.crt" 2>/dev/null
    echo "ca : créée"
    ;;
  serveur)
    [[ $# -ge 2 ]] || erreur "usage : pki.sh serveur <dossier> <nom> <SAN>..."
    nom=$1; shift
    san=$(IFS=,; echo "$*")
    [[ $san =~ ^((IP|DNS):[A-Za-z0-9.:-]+,?)+$ ]] || erreur "SAN invalide : $san"
    signer "$dossier" "$nom" "/O=VidP-Edge/CN=$nom" \
      "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=$san\n"
    ;;
  client)
    [[ $# -eq 1 ]] || erreur "usage : pki.sh client <dossier> <nœud>"
    # Règle des identifiants de l'API (IDENT, common/contrat.py), CN de 63 caractères au plus : le CN est comparé au nœud de l'URL.
    [[ $1 =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] || erreur "nom de nœud invalide : $1"
    signer "$dossier" "$1" "/O=VidP-Edge/CN=$1" \
      "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=clientAuth\n"
    ;;
  *) erreur "commande inconnue : $commande" ;;
esac

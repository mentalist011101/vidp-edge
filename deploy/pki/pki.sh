#!/usr/bin/env bash
# Autorité de certification et certificats du mTLS Edge ↔ Cloud (S5-1, D9).
#
#   pki.sh ca      <dossier>                    CA : ca.key, ca.crt
#   pki.sh serveur <dossier> <nom> <SAN>...     certificat serveur (Nginx du Cloud), SAN du type
#                                               IP:10.0.0.5 ou DNS:cloud
#   pki.sh client  <dossier> <nœud>             certificat client d'un Edge, CN = nom du nœud
#   pki.sh crl     <dossier>                    liste de révocation crl.pem (vide au départ),
#                                               refaite seulement si elle est périmée ou en retard
#   pki.sh revoquer <dossier> <nœud> [<série>]  révoque le certificat actuel du nœud (#178) ;
#                                               avec <série>, seulement si c'est bien lui, et
#                                               sans rien faire si cette série est déjà révoquée
#
# Révocation (#178, D9) : base openssl index.txt (+ crlnumber) et crl.pem, à côté de la CA. Nginx
# lit crl.pem (ssl_crl). Le certificat révoqué part dans revoques/, sa clé est détruite : le
# prochain « pki.sh client » (rôle Ansible pki) donne au nœud un certificat neuf, avec une autre
# clé et un autre numéro de série. index.txt, crlnumber et crl.pem sont publics (aucun secret).
#
# Idempotent : un fichier déjà présent n'est pas refait (relancer le déploiement ne change pas les
# certificats). Clés EC P-256, signatures SHA-256 ; clés privées en 0600. Lancé par le rôle
# Ansible `pki` sur la machine de contrôle ; la clé de la CA est ensuite chiffrée par Ansible Vault.
set -euo pipefail

JOURS_CA=${PKI_JOURS_CA:-1825}        # 5 ans : la durée du projet et des redéploiements
JOURS_FEUILLE=${PKI_JOURS_FEUILLE:-397}  # 13 mois
# Validité d'une liste de révocation. Une liste périmée fait refuser TOUS les Edge par Nginx : elle
# est refaite dès qu'il lui reste moins de MARGE_CRL jours (chaque passage du rôle pki).
JOURS_CRL=${PKI_JOURS_CRL:-397}
MARGE_CRL=${PKI_MARGE_CRL:-30}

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

# Configuration minimale d'« openssl ca », pour la seule révocation (les certificats sont signés
# par « openssl x509 -req » ci-dessus).
config_ca() {  # <dossier> -> chemin d'un fichier de configuration temporaire
  local d cnf
  d=$(cd "$1" && pwd)
  cnf=$(mktemp)
  cat > "$cnf" <<FIN
[ ca ]
default_ca = vidp
[ vidp ]
database = $d/index.txt
crlnumber = $d/crlnumber
certificate = $d/ca.crt
private_key = $d/ca.key
default_md = sha256
default_crl_days = $JOURS_CRL
unique_subject = no
FIN
  echo "$cnf"
}

base_revocation() {  # <dossier> : index.txt et crlnumber, créés vides au besoin
  [[ -s $1/ca.key && -s $1/ca.crt ]] || erreur "CA absente dans $1 (pki.sh ca $1)"
  [[ -e $1/index.txt ]] || : > "$1/index.txt"
  [[ -s $1/crlnumber ]] || echo 1000 > "$1/crlnumber"
}

# Numéros de série, en hexadécimal majuscule sans zéro de tête, triés.
series_index() { awk -F'\t' '$1 == "R" { print $4 }' "$1/index.txt" | normaliser; }
series_crl() {
  openssl crl -in "$1/crl.pem" -noout -text 2>/dev/null \
    | sed -n 's/^ *Serial Number: *//p' | normaliser
}
normaliser() { tr 'a-f' 'A-F' | sed 's/^0*//' | sort -u; }

generer_crl() {  # <dossier>
  local cnf
  cnf=$(config_ca "$1")
  openssl ca -config "$cnf" -gencrl -out "$1/crl.pem.tmp" 2>/dev/null \
    || { rm -f "$cnf" "$1/crl.pem.tmp"; erreur "liste de révocation non générée"; }
  rm -f "$cnf" "$1"/*.old
  mv "$1/crl.pem.tmp" "$1/crl.pem"
}

crl_a_refaire() {  # <dossier> -> raison sur la sortie, ou rien si la liste est à jour
  local d=$1 fin
  if [[ ! -s $d/crl.pem ]]; then echo "absente"; return; fi
  # « openssl crl -verify » rend 0 même en échec : seul son message fait foi.
  if [[ $(openssl crl -in "$d/crl.pem" -noout -verify -CAfile "$d/ca.crt" 2>&1) != "verify OK" ]]; then
    echo "pas signée par cette CA"; return
  fi
  if [[ $(series_index "$d") != "$(series_crl "$d")" ]]; then echo "révocations à ajouter"; return; fi
  fin=$(openssl crl -in "$d/crl.pem" -noout -nextupdate | sed 's/^nextUpdate=//')
  if (( $(date -d "$fin" +%s) - $(date +%s) < MARGE_CRL * 86400 )); then
    echo "expire le $fin"
  fi
}

[[ $# -ge 2 ]] || erreur "usage : pki.sh ca|serveur|client|crl|revoquer <dossier> ..."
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
  crl)
    base_revocation "$dossier"
    raison=$(crl_a_refaire "$dossier")
    if [[ -z $raison ]]; then echo "crl : déjà à jour"; exit 0; fi
    generer_crl "$dossier"
    echo "crl : refaite ($raison)"
    ;;
  revoquer)
    [[ $# -ge 1 && $# -le 2 ]] || erreur "usage : pki.sh revoquer <dossier> <nœud> [<série>]"
    [[ $1 =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] || erreur "nom de nœud invalide : $1"
    noeud=$1 attendue=${2:-}
    base_revocation "$dossier"
    if [[ -n $attendue ]]; then
      [[ $attendue =~ ^[0-9A-Fa-f]+$ ]] || erreur "série invalide : $attendue"
      attendue=$(echo "$attendue" | normaliser)
      if series_index "$dossier" | grep -qx "$attendue"; then
        echo "$noeud : série $attendue déjà révoquée"
        exit 0
      fi
    fi
    [[ -s $dossier/$noeud.crt ]] || erreur "$noeud : aucun certificat actuel dans $dossier"
    openssl verify -CAfile "$dossier/ca.crt" "$dossier/$noeud.crt" >/dev/null 2>&1 \
      || erreur "$noeud : certificat non signé par cette CA"
    serie=$(openssl x509 -in "$dossier/$noeud.crt" -noout -serial | sed 's/^serial=//')
    if [[ -n $attendue && $(echo "$serie" | normaliser) != "$attendue" ]]; then
      erreur "$noeud : la série $attendue n'est pas celle du certificat actuel ($serie)"
    fi
    cnf=$(config_ca "$dossier")
    openssl ca -config "$cnf" -revoke "$dossier/$noeud.crt" -crl_reason keyCompromise \
      >/dev/null 2>&1 || { rm -f "$cnf"; erreur "$noeud : révocation refusée par openssl"; }
    rm -f "$cnf"
    generer_crl "$dossier"
    mkdir -p "$dossier/revoques"
    mv "$dossier/$noeud.crt" "$dossier/revoques/$noeud-$serie.crt"
    rm -f "$dossier/$noeud.key"
    echo "$noeud : révoqué (série $serie)"
    ;;
  *) erreur "commande inconnue : $commande" ;;
esac

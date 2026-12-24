#!/usr/bin/env bash
# Outils du poste de contrôle de VidP-Edge (S5-5) : la machine d'où l'on déploie, pas une
# machine du système. Ubuntu 24.04 (ou Debian récente), avec sudo et Internet.
#
#   deploy/preparer_controle.sh
#   source ~/.vidp-outils/bin/activate
#
# Installe, versions épinglées :
#   - Ansible et ansible-lint (deploy/ansible/requirements.txt) dans un environnement Python 3.13
#     créé par uv : Ansible 15 demande Python 3.13, Ubuntu 24.04 fournit 3.12 ;
#   - cosign (vérification des signatures de nos images, D9), même version et même empreinte
#     que deploy/terraform/preparer_hote.sh ;
#   - skopeo (copie des images sans registre, D12), openssl, ssh, git, curl, depuis apt.
# Dossier de l'environnement : VIDP_OUTILS (par défaut ~/.vidp-outils). Idempotent.
set -euo pipefail

racine=$(cd "$(dirname "$0")/.." && pwd)
outils=${VIDP_OUTILS:-$HOME/.vidp-outils}
UV_VERSION=0.13.9   # même version que le README (développement)

# Versions et empreintes de cosign : une seule source, le script de l'hôte des VM.
eval "$(grep -E '^COSIGN_(VERSION|SHA256)=' "$racine/deploy/terraform/preparer_hote.sh" | sed 's/ *#.*$//')"
: "${COSIGN_VERSION:?} ${COSIGN_SHA256:?}"

sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
  skopeo openssl openssh-client git curl ca-certificates pipx

# uv, puis l'environnement Python 3.13 d'Ansible (uv télécharge Python 3.13 s'il manque).
export PATH="$HOME/.local/bin:$PATH"
if ! uv --version 2>/dev/null | grep -q "^uv $UV_VERSION"; then
  pipx install --force "uv==$UV_VERSION"
fi
if [ ! -x "$outils/bin/python" ]; then
  uv venv --python 3.13 "$outils"
fi
uv pip install --python "$outils/bin/python" -r "$racine/deploy/ansible/requirements.txt"

if ! cosign version 2>/dev/null | grep -q "GitVersion: *${COSIGN_VERSION}$"; then
  tmp=$(mktemp -d)
  curl -sSfL -o "$tmp/cosign" \
    "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/cosign-linux-amd64"
  echo "${COSIGN_SHA256}  $tmp/cosign" | sha256sum -c -
  sudo install -m 0755 "$tmp/cosign" /usr/local/bin/cosign
  rm -rf "$tmp"
fi

"$outils/bin/ansible" --version | head -n 1
cosign version 2>/dev/null | grep GitVersion
skopeo --version
echo "Prêt. Dans chaque nouveau terminal : source $outils/bin/activate"

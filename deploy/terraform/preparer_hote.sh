#!/usr/bin/env bash
# Préparation d'un hôte neuf pour les VM de VidP-Edge (T3) : la même pour un Codespace et pour la
# machine du job « VM » de la CI. Installe KVM et libvirt, Terraform et cosign (versions et
# empreintes épinglées), télécharge l'image Ubuntu 24.04 (empreinte vérifiée).
#
#   deploy/terraform/preparer_hote.sh <dossier des disques des VM> <chemin de l'image Ubuntu>
#
# Idempotent : une seconde exécution ne refait que ce qui manque. Échoue tôt si le disque des VM
# n'a pas la place du déploiement (VIDP_PIC_DISQUE_GO, en Go).
set -euo pipefail

TERRAFORM_VERSION=1.17.3
TERRAFORM_SHA256=c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510
COSIGN_VERSION=v3.1.7   # même version que le workflow « Images »
COSIGN_SHA256=51c91de4d1a42872db0067b48518175e8cb08f6c1d53c21bdc8cb1c552f53afe
UBUNTU_IMAGE=https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img
UBUNTU_SHA256=ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2

pool=${1:?dossier des disques des VM}
image=${2:?chemin de l image Ubuntu}

if [ ! -e /dev/kvm ]; then
  echo "pas de /dev/kvm : cet hôte ne permet pas la virtualisation imbriquée (VM KVM impossibles)" >&2
  exit 1
fi
# Accès à /dev/kvm pour tous (recette de GitHub pour ses machines Linux hébergées).
if [ -d /etc/udev/rules.d ] && command -v udevadm >/dev/null; then
  echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' \
    | sudo tee /etc/udev/rules.d/99-kvm4all.rules >/dev/null
  sudo udevadm control --reload-rules 2>/dev/null && sudo udevadm trigger --name-match=kvm || true
fi
sudo chmod 666 /dev/kvm

sudo apt-get update -q
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
  libvirt-daemon-system qemu-system-x86 qemu-utils genisoimage dnsmasq-base netcat-openbsd xsltproc \
  unzip curl ca-certificates skopeo

# Disques hors des dossiers que connaît AppArmor : pas de profil par VM.
grep -qx 'security_driver = "none"' /etc/libvirt/qemu.conf \
  || echo 'security_driver = "none"' | sudo tee -a /etc/libvirt/qemu.conf >/dev/null
# libvirtd : par systemd quand il existe (CI), lancé directement sinon (conteneur d'un Codespace).
if [ -d /run/systemd/system ]; then
  sudo systemctl restart libvirtd
else
  sudo pkill -x libvirtd || true
  pgrep -x virtlogd >/dev/null || sudo virtlogd -d
  sudo libvirtd -d
fi
for _ in $(seq 30); do [ -S /var/run/libvirt/libvirt-sock ] && break; sleep 1; done
sudo chmod 666 /var/run/libvirt/libvirt-sock
sudo mkdir -p "$pool"

# Espace disque (#256) : le déploiement occupe au plus PIC_DISQUE_GO sur le disque des VM (disques
# des VM, image Ubuntu, cache du poste quand il est sur le même disque), pic mesuré par la variante
# « Codespace » du workflow VM (17,7 et 17,9 Go le 2026-12-29, archives effacées du poste). Échec ici
# plutôt qu'en pleine copie, quand libvirt met les VM en
# pause faute de place (T6). Ce qui est déjà en place compte comme acquis.
PIC_DISQUE_GO=${VIDP_PIC_DISQUE_GO:-19}
cache="$(cd "$(dirname "$0")/.." && pwd)/ansible/.cache"
deja=0
for chemin in "$pool" "$image" "$cache"; do
  [ -e "$chemin" ] || continue
  [ "$(stat -c %d "$chemin")" = "$(stat -c %d "$pool")" ] || continue
  deja=$((deja + $(sudo du -s -B1 "$chemin" | cut -f1)))
done
libre=$(df -B1 --output=avail "$pool" | tail -1)
if [ $((libre + deja)) -lt $((PIC_DISQUE_GO * 1000000000)) ]; then
  echo "espace insuffisant sous $pool : $((libre / 1000000)) Mo libres et $((deja / 1000000)) Mo déjà en place," \
    "il faut ${PIC_DISQUE_GO} Go en tout (pic du déploiement, #256)" >&2
  exit 1
fi

travail=$(mktemp -d)
trap 'rm -rf "$travail"' EXIT
if ! terraform version 2>/dev/null | grep -q "v${TERRAFORM_VERSION}$"; then
  curl -sSfL -o "$travail/tf.zip" \
    "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip"
  echo "${TERRAFORM_SHA256}  $travail/tf.zip" | sha256sum -c -
  sudo unzip -o -q "$travail/tf.zip" terraform -d /usr/local/bin
fi
if ! cosign version 2>/dev/null | grep -q "${COSIGN_VERSION#v}"; then
  curl -sSfL -o "$travail/cosign" \
    "https://github.com/sigstore/cosign/releases/download/${COSIGN_VERSION}/cosign-linux-amd64"
  echo "${COSIGN_SHA256}  $travail/cosign" | sha256sum -c -
  sudo install -m 0755 "$travail/cosign" /usr/local/bin/cosign
fi
if ! echo "${UBUNTU_SHA256}  $image" | sha256sum -c - >/dev/null 2>&1; then
  curl -sSfL -o "$image" "$UBUNTU_IMAGE"
  echo "${UBUNTU_SHA256}  $image" | sha256sum -c -
fi

ls -l /dev/kvm
virsh -c qemu:///system version
terraform version | head -1

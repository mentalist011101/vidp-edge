#!/usr/bin/env bash
# Répétition T6 (#222, #258) en une commande, dans un Codespace neuf de 4 cœurs, 16 Go et 32 Go
# de disque (PROTOCOLE.md, point 12). Chiffres non comptés : la répétition vérifie que la
# campagne tiendra, elle ne mesure rien pour le rapport.
#
#   deploy/terraform/repetition_t6.sh [--sortie DOSSIER] [--secrets FICHIER]
#       [--mot-de-passe-vault FICHIER] [--essai MODE:PERTURBATION | --sans-essai]
#
# Réutilise ce qui existe : preparer_controle.sh (Ansible), preparer_hote.sh (KVM, libvirt,
# Terraform, place sur le disque), epinglage.py, redeployer.py (VM, site.yml, premier segment,
# chronométrés), suivre_disque.sh (pic de disque), python -m experiments.essai (un essai).
#
# Étapes, chacune chronométrée (UTC, milliseconde) dans etapes.tsv :
#   depart        df -h, commit (HEAD et origin/main), arbre modifié ou non
#   verifications /dev/kvm, secrets (et mot de passe d'Ansible Vault s'ils sont chiffrés)
#   outils, hote  preparer_controle.sh puis preparer_hote.sh
#   images        images.json : celui du dépôt, sinon la dernière exécution réussie du workflow
#                 « Images » sur main (gh)
#   epinglage     epinglage.py selon lscpu
#   swtpm         swtpm dans le Codespace (#59) : installation, état d'un TPM 2.0, vTPM de libvirt
#   deploiement   redeployer.py --tfvars codespace.tfvars (VM, site.yml, premier segment)
#   cloud_4go     #58 : une retranscription faite au Cloud, aucun arrêt faute de mémoire
#   essai         un essai complet (HY:P2 par défaut) : taille de son dossier
#   remise_a_zero la procédure de remise à zéro de l'essai, seule, chronométrée
#
# Pièges de la première répétition (2026-12-29), réglés ici : ANSIBLE_CONFIG exporté (le
# dossier du dépôt est ouvert en écriture à tous dans un Codespace, et Ansible y ignore alors
# ansible.cfg) ; inventaire lu par « terraform output -no-color » (redeployer.py) ; secrets hors
# du dépôt (un fichier non suivi y ferait refuser le démarrage de la campagne, point 13).
#
# Le disque de /workspaces est surveillé en arrière-plan : sous 1 Go libre, l'étape en cours est
# arrêtée et les VM sont éteintes, avant que libvirt les mette en pause sur une erreur d'écriture
# (T6 : « paused (I/O error) », Ansible bloqué sans message). Les disques des VM restent en place.
#
# Le compte rendu (rapport.md) est écrit à la fin, même après un échec ou un arrêt. Le dossier de
# sortie est hors du dépôt par défaut (/workspaces/t6-<horodatage>).
set -uo pipefail

RACINE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TERRAFORM="$RACINE/deploy/terraform"
ANSIBLE="$RACINE/deploy/ansible"
DISQUE=${VIDP_T6_DISQUE:-/workspaces}                  # disque surveillé
SEUIL_LIBRE=${VIDP_T6_SEUIL_LIBRE:-1073741824}         # 1 Go (octets)
INTERVALLE=${VIDP_T6_INTERVALLE:-5}                    # secondes entre deux relevés
POOL="$DISQUE/vidp-pool"
IMAGE_UBUNTU="$DISQUE/ubuntu.img"
CLE="$HOME/.ssh/vidp"
TFVARS=codespace.tfvars
ETAPES_DE_DEPLOIEMENT="cloud_4go essai remise_a_zero"  # sautées si le déploiement échoue

# --- relevés --------------------------------------------------------------------------------

horodatage() { date -u +%Y-%m-%dT%H:%M:%S.%3NZ; }
millisecondes() { date +%s%3N; }
espace_libre() { df -B1 --output=avail "$DISQUE" | tail -1 | tr -d ' '; }

# etape NOM COMMANDE... : chronomètre une étape et l'inscrit dans etapes.tsv (nom, début, fin,
# durée en secondes, statut, détail). La commande tourne dans son propre groupe de processus
# (setsid), que la surveillance du disque peut arrêter d'un coup.
etape() {
  local nom=$1
  shift
  if [ -e "$SORTIE/ARRET_DISQUE" ]; then
    printf '%s\t\t\t\tnon lancée\tarrêt pour disque plein\n' "$nom" >> "$SORTIE/etapes.tsv"
    return 1
  fi
  echo "== $nom"
  local debut debut_ms code statut detail=""
  debut=$(horodatage)
  debut_ms=$(millisecondes)
  setsid --wait bash -c '"$@"' "$nom" "$@" >> "$SORTIE/journaux/$nom.log" 2>&1 &
  echo $! > "$SORTIE/groupe_en_cours"
  wait $!
  code=$?
  rm -f "$SORTIE/groupe_en_cours"
  if [ -e "$SORTIE/ARRET_DISQUE" ]; then
    statut="arrêtée"
    detail="disque plein (moins de $((SEUIL_LIBRE / 1000000)) Mo libres)"
  elif [ "$code" = 0 ]; then
    statut="réussie"
  else
    statut="échouée"
    detail="code $code, voir journaux/$nom.log"
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$nom" "$debut" "$(horodatage)" \
    "$(awk -v d="$(( $(millisecondes) - debut_ms ))" 'BEGIN { printf "%.3f", d / 1000 }')" \
    "$statut" "$detail" >> "$SORTIE/etapes.tsv"
  echo "   $statut${detail:+ ($detail)}"
  [ "$statut" = "réussie" ]
}

sautee() {  # sautee NOM RAISON
  printf '%s\t\t\t\tnon lancée\t%s\n' "$1" "$2" >> "$SORTIE/etapes.tsv"
  echo "== $1 : non lancée ($2)"
}

# Surveillance du disque : un relevé toutes les INTERVALLE secondes dans disque.tsv (heure,
# octets libres). Sous SEUIL_LIBRE : ARRET_DISQUE, groupe de l'étape en cours arrêté, VM éteintes.
surveiller_disque() {
  local libre
  while true; do
    libre=$(espace_libre)
    printf '%s\t%s\n' "$(horodatage)" "$libre" >> "$SORTIE/disque.tsv"
    if [ "$libre" -lt "$SEUIL_LIBRE" ]; then
      echo "$(horodatage) $libre octets libres sous $DISQUE" > "$SORTIE/ARRET_DISQUE"
      if [ -s "$SORTIE/groupe_en_cours" ]; then
        kill -TERM -- "-$(cat "$SORTIE/groupe_en_cours")" 2>/dev/null || true
      fi
      eteindre_vm
      return 0
    fi
    sleep "$INTERVALLE"
  done
}

eteindre_vm() {
  command -v virsh >/dev/null || return 0
  local vm
  for vm in $(virsh -c qemu:///system list --name 2>/dev/null | grep '^vidp-'); do
    virsh -c qemu:///system destroy "$vm" >/dev/null 2>&1 || true
  done
}

# --- étapes -----------------------------------------------------------------------------------

depart() {
  df -h > "$SORTIE/df-depart.txt"
  git -C "$RACINE" fetch -q origin main 2>/dev/null || echo "origin/main non relu (réseau ?)"
  {
    echo "commit=$(git -C "$RACINE" rev-parse HEAD)"
    echo "origin_main=$(git -C "$RACINE" rev-parse origin/main 2>/dev/null || echo inconnu)"
    echo "arbre_modifie=$([ -n "$(git -C "$RACINE" status --porcelain)" ] && echo oui || echo non)"
  } > "$SORTIE/version.txt"
  git -C "$RACINE" status --porcelain > "$SORTIE/git-status.txt"
  cat "$SORTIE/df-depart.txt" "$SORTIE/version.txt"
}

verifications() {
  local ok=0
  [ -e /dev/kvm ] || { echo "pas de /dev/kvm : virtualisation imbriquée indisponible"; ok=1; }
  if [ ! -r "$SECRETS" ]; then
    echo "secrets absents : $SECRETS (k3s_jeton, postgres_mot_de_passe, grafana_mot_de_passe)"
    ok=1
  elif [ "$(head -c 14 "$SECRETS")" = "\$ANSIBLE_VAULT" ]; then
    if [ -z "$MOT_DE_PASSE" ] || [ ! -r "$MOT_DE_PASSE" ]; then
      echo "secrets chiffrés : mot de passe d'Ansible Vault introuvable (--mot-de-passe-vault)"
      ok=1
    fi
  fi
  case "$SECRETS" in "$RACINE"/*) echo "secrets dans le dépôt : à placer hors du dépôt (point 13)"; ok=1 ;; esac
  # Vidéo de edge-a (point 1) : sans elle, la caméra diffuse une mire. Le déploiement passe,
  # mais l'essai est invalide (empreinte, point 9) : signalé, pas bloquant.
  local attendue lue
  # shellcheck disable=SC2016  # accents graves du tableau Markdown, pas une substitution
  attendue=$(grep -oE '^\| edge-a \| C1 \| cam1\.mp4 \| `[0-9a-f]{64}`' "$RACINE/experiments/videos.md" | grep -oE '[0-9a-f]{64}')
  lue=$(sha256sum "$RACINE/camera/videos/cam1.mp4" 2>/dev/null | cut -d' ' -f1)
  if [ -z "$lue" ]; then
    echo "camera/videos/cam1.mp4 absente : mire, essai invalide" | tee "$SORTIE/video.txt"
  elif [ "$lue" != "$attendue" ]; then
    echo "camera/videos/cam1.mp4 : empreinte $lue, attendue $attendue : essai invalide" | tee "$SORTIE/video.txt"
  else
    echo "camera/videos/cam1.mp4 conforme à experiments/videos.md" | tee "$SORTIE/video.txt"
  fi
  return $ok
}

outils() {
  "$RACINE/deploy/preparer_controle.sh"
}

hote() {
  "$TERRAFORM/preparer_hote.sh" "$POOL" "$IMAGE_UBUNTU"
}

images() {
  if [ -s "$ANSIBLE/images.json" ]; then
    echo "images.json du dépôt"
  else
    local run
    run=$(gh run list --workflow images.yml --branch main --status success --limit 1 \
      --json databaseId -q '.[0].databaseId') || return 1
    gh run download "$run" --name images --dir "$ANSIBLE" || return 1
    echo "images.json de l'exécution $run du workflow « Images »"
    gh run view "$run" --json headSha -q .headSha > "$SORTIE/images-commit.txt" || true
  fi
  cp "$ANSIBLE/images.json" "$SORTIE/images.json"
}

epinglage() {
  (cd "$TERRAFORM" && lscpu -p=CPU,CORE,SOCKET | python3 epinglage.py --sortie epinglage.auto.tfvars.json) \
    | tee "$SORTIE/epinglage.json"
}

swtpm() {
  # #59 : la clé du disque de l'Edge est scellée dans un vTPM (swtpm sur l'hôte). On vérifie
  # que swtpm s'installe, crée l'état d'un TPM 2.0, et que libvirt propose le vTPM émulé.
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends swtpm swtpm-tools \
    || return 1
  local etat
  etat=$(mktemp -d)
  swtpm_setup --tpm2 --tpmstate "$etat" --createek --overwrite || { rm -rf "$etat"; return 1; }
  rm -rf "$etat"
  local capacites
  capacites=$(virsh -c qemu:///system domcapabilities --virttype kvm | grep -A12 '<tpm ')
  echo "$capacites"
  grep -q "<value>emulator</value>" <<< "$capacites"
}

deploiement() {
  mkdir -p "$HOME/.ssh"
  [ -f "$CLE" ] || ssh-keygen -q -t ed25519 -N '' -f "$CLE"
  python3 "$RACINE/deploy/redeployer.py" --tfvars "$TFVARS" --secrets "$SECRETS" \
    --image-ubuntu "$IMAGE_UBUNTU" --cle-ssh "$CLE" --dossier-pool "$POOL" \
    --effacer-image-ubuntu --sortie "$SORTIE/redeploiement"
}

ansible_cloud() {  # ansible_cloud MODULE ARGUMENTS
  (cd "$ANSIBLE" && ansible cloud -i inventaires/terraform.yml -m "$1" -a "$2")
}

cloud_4go() {
  # #58, comme la variante « Codespace » du workflow VM : une retranscription turbo faite au
  # Cloud (30 min au plus), aucun processus tué faute de mémoire, aucun conteneur redémarré.
  local faits=0 _
  ansible_cloud ansible.builtin.command "free -m"
  for _ in $(seq 90); do
    faits=$(ansible_cloud ansible.builtin.shell "k3s kubectl -n vidp exec deploy/postgres -- psql -U vidp -d vidp -tAc \"SELECT count(*) FROM travaux WHERE type = 'retranscription' AND etat = 'fait'\"" | tail -1)
    echo "retranscriptions faites au Cloud : $faits"
    [ "${faits:-0}" -ge 1 ] 2>/dev/null && break
    sleep 20
  done
  [ "${faits:-0}" -ge 1 ] 2>/dev/null || return 1
  ansible_cloud ansible.builtin.shell "journalctl -k --no-pager | grep -iE 'out of memory|oom-kill' && exit 1 || true" || return 1
  ansible_cloud ansible.builtin.shell "k3s kubectl -n vidp get pods -o custom-columns=NOM:.metadata.name,REDEMARRAGES:.status.containerStatuses[*].restartCount,RAISON:.status.containerStatuses[*].lastState.terminated.reason"
  ansible_cloud ansible.builtin.shell "! k3s kubectl -n vidp get pods -o jsonpath='{.items[*].status.containerStatuses[*].lastState.terminated.reason}' | grep -q OOMKilled"
}

# Configuration du pilote k3s de l'essai (experiments/essai/k3s.exemple.json) : adresses de
# l'inventaire, carte réseau de edge-a lue sur la VM, remise des variables par Ansible.
configuration_essai() {
  python3 - "$ANSIBLE/inventaires/terraform.yml" "$1" "$SECRETS" "$MOT_DE_PASSE" <<'PY' > "$SORTIE/essai-k3s.json"
import json, sys
import yaml
inventaire, carte, secrets, mot_de_passe = sys.argv[1:5]
groupes = yaml.safe_load(open(inventaire))["all"]["children"]
hotes = {nom: h["ansible_host"] for g in groupes.values() for nom, h in g["hosts"].items()}
remettre = ["ansible-playbook", "-i", "deploy/ansible/inventaires/terraform.yml",
            "deploy/ansible/site.yml", "--tags", "services", "-e", "@" + secrets]
if mot_de_passe:
    remettre += ["--vault-password-file", mot_de_passe]
print(json.dumps({"hotes": hotes, "cartes": {"edge-a": carte}, "utilisateur": "ubuntu",
                  "remettre_variables": remettre}, indent=1))
PY
}

essai() {
  local carte
  carte=$(cd "$ANSIBLE" && ansible edge-a -i inventaires/terraform.yml -m ansible.builtin.shell \
    -a "ip -o route get 10.77.0.20" | grep -o 'dev [^ ]*' | head -1 | cut -d' ' -f2)
  [ -n "$carte" ] || { echo "carte réseau de edge-a introuvable"; return 1; }
  configuration_essai "$carte" || return 1
  (cd "$RACINE" && uv run -q --extra experiences python -m experiments.essai --pilote k3s --config "$SORTIE/essai-k3s.json" \
    --runs "$SORTIE/essais" lancer --mode "${ESSAI%%:*}" --perturbation "${ESSAI##*:}") || return 1
  du -sb "$SORTIE"/essais/* | tee "$SORTIE/taille-essai.txt"
}

remise_a_zero() {
  (cd "$RACINE" && uv run -q --extra experiences python - "$SORTIE/essai-k3s.json" "${ESSAI%%:*}" <<'PY')
import json, sys
from experiments.essai import plan
from experiments.essai.pilote import PiloteK3s
c = json.load(open(sys.argv[1]))
PiloteK3s(hotes=c["hotes"], cartes=c["cartes"], utilisateur=c["utilisateur"],
          remettre_variables=c["remettre_variables"]).remise_a_zero(plan.MODES[sys.argv[2]])
PY
}

# --- compte rendu -----------------------------------------------------------------------------

rapport() {
  df -h > "$SORTIE/df-fin.txt"
  VIDP_SUIVI_UNE_FOIS=1 "$TERRAFORM/suivre_disque.sh" "$SORTIE/disque-fin.txt" \
    "$POOL" "$IMAGE_UBUNTU" "$ANSIBLE/.cache" 2>/dev/null
  python3 - "$SORTIE" "$SEUIL_LIBRE" "$ESSAI" <<'PY'
import csv, json, pathlib, sys
sortie, seuil, essai = pathlib.Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]

def lire(nom):
    f = sortie / nom
    return f.read_text().strip() if f.exists() else ""

etapes = [dict(zip(["nom", "debut", "fin", "duree_s", "statut", "detail"], ligne))
          for ligne in csv.reader(open(sortie / "etapes.tsv"), delimiter="\t")]
libres = [int(l.split("\t")[1]) for l in lire("disque.tsv").splitlines() if "\t" in l]
pic = lire("pic-disque.txt").splitlines()
statut = {e["nom"]: e for e in etapes}
def etat(nom):
    e = statut.get(nom)
    return "non lancée" if e is None else e["statut"] + (f" ({e['detail']})" if e["detail"] else "")
redeploiement = sorted((sortie / "redeploiement").glob("*/etapes.json"))
sous_etapes = json.loads(redeploiement[-1].read_text())["etapes"] if redeploiement else []
debut = next((e["debut"] for e in etapes if e["debut"]), "")
fin = next((e["fin"] for e in reversed(etapes) if e["fin"]), "")
resume = {
    "version": dict(l.split("=", 1) for l in lire("version.txt").splitlines() if "=" in l),
    "images_commit": lire("images-commit.txt") or None,
    "etapes": etapes, "deploiement": sous_etapes,
    "disque": {"pic_octets": int(pic[0].split("=")[1]) if pic else None,
               "pic_detail": pic[1:], "libre_min_octets": min(libres) if libres else None,
               "seuil_arret_octets": seuil, "arret": lire("ARRET_DISQUE") or None},
    "taille_essai": lire("taille-essai.txt") or None,
}
(sortie / "rapport.json").write_text(json.dumps(resume, indent=1, ensure_ascii=False) + "\n")
go = lambda o: f"{o / 1e9:.1f} Go" if o is not None else "non relevé"
l = ["# Répétition T6 : compte rendu", "",
     "Chiffres non comptés (PROTOCOLE.md, point 12).", "",
     f"- Commit : `{resume['version'].get('commit', '?')}` (origin/main : "
     f"`{resume['version'].get('origin_main', '?')}`, arbre modifié : "
     f"{resume['version'].get('arbre_modifie', '?')})",
     f"- Images : exécution du commit `{resume['images_commit']}`" if resume["images_commit"]
     else "- Images : `images.json` du dépôt",
     f"- Début : {debut} ; fin : {fin}", "",
     "## Étapes", "", "| Étape | Début (UTC) | Durée (s) | Statut |", "|---|---|---|---|"]
l += [f"| {e['nom']} | {e['debut']} | {e['duree_s']} | {etat(e['nom'])} |" for e in etapes]
if sous_etapes:
    l += ["", "Déploiement (redeployer.py) :", "", "| Sous-étape | Durée (s) |", "|---|---|"]
    l += [f"| {e['nom']} | {e.get('duree_s', 'interrompue')} |" for e in sous_etapes]
d = resume["disque"]
l += ["", "## Disque", "",
      f"- Pic (disques des VM, image Ubuntu, cache du poste) : {go(d['pic_octets'])}",
      f"- Espace libre le plus bas sous le disque surveillé : {go(d['libre_min_octets'])}",
      f"- Arrêt pour disque plein : {d['arret'] or 'non'}",
      "- `df -h` au départ et à la fin : `df-depart.txt`, `df-fin.txt`", "",
      "## Points de T6", "", "| Point | Résultat |", "|---|---|",
      f"| Virtualisation imbriquée (`/dev/kvm`) | {etat('verifications')} |",
      f"| Épinglage | {etat('epinglage')} (voir `epinglage.json`) |",
      f"| Durée du déploiement | {etat('deploiement')} |",
      f"| Cloud en 4 Go (#58) | {etat('cloud_4go')} |",
      f"| Vidéo de edge-a | {lire('video.txt') or 'non vérifiée'} |",
      f"| Taille d'un dossier d'essai ({essai or 'aucun'}) | "
      f"{(resume['taille_essai'] or etat('essai')).replace(chr(10), ' ; ')} |",
      f"| Remise à zéro (`--remise-a-zero-min`) | {etat('remise_a_zero')} ; durée : "
      f"{statut.get('remise_a_zero', {}).get('duree_s') or 'non relevée'} s |",
      f"| `swtpm` dans le Codespace (#59) | {etat('swtpm')} |",
      "| Arrêt pour inactivité (240 min) | non testable par le script : la durée totale "
      "ci-dessus montre seulement que le Codespace est resté actif pendant ce temps |"]
(sortie / "rapport.md").write_text("\n".join(l) + "\n")
print("\n".join(l))
PY
}

# --- programme --------------------------------------------------------------------------------

usage() { sed -n '2,36p' "${BASH_SOURCE[0]}"; }

main() {
  SORTIE="$DISQUE/t6-$(date -u +%Y%m%dT%H%M%SZ)"
  SECRETS="$DISQUE/secrets.yml"
  MOT_DE_PASSE=${ANSIBLE_VAULT_PASSWORD_FILE:-}
  [ -z "$MOT_DE_PASSE" ] && [ -r "$DISQUE/vault-password" ] && MOT_DE_PASSE="$DISQUE/vault-password"
  ESSAI="HY:P2"
  while [ $# -gt 0 ]; do
    case "$1" in
      --sortie) SORTIE=$2; shift 2 ;;
      --secrets) SECRETS=$2; shift 2 ;;
      --mot-de-passe-vault) MOT_DE_PASSE=$2; shift 2 ;;
      --essai) ESSAI=$2; shift 2 ;;
      --sans-essai) ESSAI=""; shift ;;
      -h|--help) usage; return 0 ;;
      *) echo "option inconnue : $1" >&2; usage >&2; return 2 ;;
    esac
  done
  case "$SORTIE" in "$RACINE"/*) echo "--sortie hors du dépôt (point 13, règle 5)" >&2; return 2 ;; esac
  mkdir -p "$SORTIE/journaux"
  : > "$SORTIE/etapes.tsv"
  SECRETS=$(realpath -m "$SECRETS")
  [ -n "$MOT_DE_PASSE" ] && MOT_DE_PASSE=$(realpath -m "$MOT_DE_PASSE")

  export ANSIBLE_CONFIG="$ANSIBLE/ansible.cfg" ANSIBLE_PRIVATE_KEY_FILE="$CLE" ANSIBLE_HOST_KEY_CHECKING=False
  [ -n "$MOT_DE_PASSE" ] && export ANSIBLE_VAULT_PASSWORD_FILE="$MOT_DE_PASSE"
  # Ansible de preparer_controle.sh, uv (lanceur d'essais, extra « experiences »).
  export PATH="$HOME/.vidp-outils/bin:$HOME/.local/bin:$PATH"
  export RACINE TERRAFORM ANSIBLE DISQUE POOL IMAGE_UBUNTU CLE TFVARS SORTIE SECRETS MOT_DE_PASSE ESSAI
  # Les étapes tournent dans un bash à part (setsid, voir etape) : fonctions exportées.
  local fonction
  for fonction in $(compgen -A function); do export -f "${fonction?}"; done
  # SSH direct du pilote d'essai (experiments/essai) vers les VM : même clé, VM recréées à
  # chaque répétition donc clés d'hôte non retenues.
  mkdir -p "$HOME/.ssh"
  grep -q "^# vidp-t6" "$HOME/.ssh/config" 2>/dev/null || printf '%s\n' "# vidp-t6" "Host 10.77.0.*" \
    "  IdentityFile $CLE" "  StrictHostKeyChecking no" "  UserKnownHostsFile /dev/null" \
    "  LogLevel ERROR" >> "$HOME/.ssh/config"

  surveiller_disque &
  local surveillance=$!
  VIDP_SUIVI_INTERVALLE=$INTERVALLE "$TERRAFORM/suivre_disque.sh" "$SORTIE/pic-disque.txt" \
    "$POOL" "$IMAGE_UBUNTU" "$ANSIBLE/.cache" &
  local suivi=$!
  trap 'kill "$surveillance" "$suivi" 2>/dev/null' EXIT

  etape depart depart
  if etape verifications verifications \
      && etape outils outils && etape hote hote && etape images images; then
    etape epinglage epinglage
    etape swtpm swtpm
    if etape deploiement deploiement; then
      etape cloud_4go cloud_4go
      if [ -n "$ESSAI" ]; then
        etape essai essai && etape remise_a_zero remise_a_zero
      else
        sautee essai "--sans-essai"
        sautee remise_a_zero "--sans-essai"
      fi
    else
      for nom in $ETAPES_DE_DEPLOIEMENT; do sautee "$nom" "déploiement non terminé"; done
    fi
  fi
  kill "$surveillance" "$suivi" 2>/dev/null
  wait "$surveillance" "$suivi" 2>/dev/null
  rapport
  echo "Dossier de la répétition : $SORTIE"
  ! grep -qP '\t(échouée|arrêtée)\t' "$SORTIE/etapes.tsv"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi

#!/bin/bash
# Campagne de la mesure S3-0 (README.md) : PASSAGES passages, chacun sur un cluster k3d neuf
# dont le nœud unique est limité à 4 Gio et 2 CPU. Données brutes dans results/passage-N/.
#
# Prérequis : docker (cgroup v2), k3d, kubectl, python3, sudo (vidage du cache de pages avant
# chaque passage) ; images vidp-s3-0-cloud:mesure et vidp-s3-0-retranscription:mesure construites.
# Ne modifie pas le réseau de la machine.
set -euo pipefail

ici=$(cd "$(dirname "$0")" && pwd)
PASSAGES=${PASSAGES:-5}
ESSAI=${ESSAI:-2}
CLUSTER=s3-0
NOEUD=k3d-$CLUSTER-server-0
K3S_IMAGE=rancher/k3s:v1.35.11-k3s1
IMAGES=(vidp-s3-0-cloud:mesure vidp-s3-0-retranscription:mesure postgres:17.12-alpine
        nginx:1.27-alpine)
REPOS_S=60
DELAI_RETRANSCRIPTION_S=3600

horodatage() { date -u +%Y-%m-%dT%H:%M:%S.%3NZ; }

for image in postgres:17.12-alpine nginx:1.27-alpine; do docker pull -q "$image" >/dev/null; done

for n in $(seq 1 "$PASSAGES"); do
    dossier="$ici/results/essai-$ESSAI/passage-$n"
    rm -rf "$dossier"; mkdir -p "$dossier"
    phases="$dossier/phases.csv"; echo "ts,phase" > "$phases"
    phase() { echo "$(horodatage),$1" >> "$phases"; echo "[passage $n] $1"; }

    k3d cluster delete "$CLUSTER" >/dev/null 2>&1 || true
    phase creation
    k3d cluster create "$CLUSTER" --servers 1 --agents 0 --no-lb --image "$K3S_IMAGE" \
        --servers-memory 4g --wait --timeout 300s >/dev/null
    docker update --cpus 2 "$NOEUD" >/dev/null
    k3d image import -c "$CLUSTER" "${IMAGES[@]}" >/dev/null
    # Cache de pages laissé par l'import des images (fichiers écrits dans le nœud) : vidé pour
    # que chaque passage parte du même état.
    sync; sudo sh -c 'echo 1 > /proc/sys/vm/drop_caches'

    id=$(docker inspect -f '{{.Id}}' "$NOEUD")
    arret="$dossier/.arret"
    python3 "$ici/echantillonner.py" "$id" "$dossier/echantillons.csv" "$arret" &
    echantillonneur=$!

    phase deploiement
    # Essai 2 : PostgreSQL d'abord, attendu prêt, puis l'API et Nginx. À l'essai 1, l'API
    # attendait la base 60 s puis s'arrêtait (comportement prévu, D6) : un redémarrage par
    # passage, sans lien avec la mémoire (README, « Essai 1 »).
    kubectl apply -f "$ici/manifestes/cloud.yaml" -l etape=base >/dev/null
    kubectl -n vidp rollout status deployment/postgres --timeout=300s >/dev/null
    kubectl apply -f "$ici/manifestes/cloud.yaml" >/dev/null
    for d in postgres cloud nginx; do
        kubectl -n vidp rollout status "deployment/$d" --timeout=300s >/dev/null
    done
    kubectl -n kube-system wait --for=condition=Ready pod --all --timeout=300s >/dev/null || true

    phase repos
    sleep "$REPOS_S"

    phase retranscription
    kubectl apply -f "$ici/manifestes/retranscription.yaml" >/dev/null
    fin=$((SECONDS + DELAI_RETRANSCRIPTION_S)); etat=delai_depasse
    while [ "$SECONDS" -lt "$fin" ]; do
        if kubectl -n vidp wait --for=condition=complete job/retranscription --timeout=10s \
                >/dev/null 2>&1; then etat=complete; break; fi
        if kubectl -n vidp wait --for=condition=failed job/retranscription --timeout=1s \
                >/dev/null 2>&1; then etat=echec; break; fi
    done
    phase "fin_$etat"
    sleep 5

    touch "$arret"; wait "$echantillonneur" || true
    # Données brutes du passage.
    kubectl -n vidp logs job/retranscription > "$dossier/retranscription.log" 2>&1 || true
    # Journaux de chaque conteneur du Cloud, et de son exécution précédente s'il a redémarré.
    for pod in $(kubectl -n vidp get pods -o name); do
        nom=${pod#pod/}
        kubectl -n vidp logs "$pod" --all-containers > "$dossier/logs-$nom.txt" 2>&1 || true
        kubectl -n vidp logs "$pod" --all-containers --previous \
            > "$dossier/logs-$nom-precedent.txt" 2>/dev/null || rm -f "$dossier/logs-$nom-precedent.txt"
    done
    kubectl get pods -A -o json > "$dossier/pods.json"
    kubectl get events -A --sort-by=.lastTimestamp > "$dossier/evenements.txt" 2>&1 || true
    kubectl get node -o json > "$dossier/noeud.json"
    kubectl top pods -A > "$dossier/top-pods.txt" 2>&1 || true
    python3 - "$dossier/passage.json" "$n" "$etat" <<'PY'
import json, platform, subprocess, sys
def sortie(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.strip()
    except OSError:
        return ""
cpu = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "")
json.dump({
    "passage": int(sys.argv[2]), "etat_retranscription": sys.argv[3],
    "cpu_hote": cpu, "noyau": platform.release(),
    "commit": sortie("git", "rev-parse", "HEAD"),
    "versions": {"k3d": sortie("k3d", "version"), "docker": sortie("docker", "version", "-f", "{{.Server.Version}}"),
                 "kubectl": sortie("kubectl", "version", "--client")},
    "images": {i: sortie("docker", "image", "inspect", "-f", "{{.Id}}", i)
               for i in ["vidp-s3-0-cloud:mesure", "vidp-s3-0-retranscription:mesure",
                         "postgres:17.12-alpine", "nginx:1.27-alpine"]},
    "k3s_image": "rancher/k3s:v1.35.11-k3s1", "limite_memoire": "4g", "cpus": 2,
}, open(sys.argv[1], "w"), indent=2)
PY
    k3d cluster delete "$CLUSTER" >/dev/null
done

python3 "$ici/analyse.py" "$ici/results/essai-$ESSAI"

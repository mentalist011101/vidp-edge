#!/usr/bin/env bash
# Lance (ou reprend) la campagne du banc k3s en tâche détachée ; à relancer après un
# redémarrage de la machine : les passages terminés sont gardés, un passage interrompu est
# renommé et refait (banc.py). Journal : results/campagne.log.
set -euo pipefail
ici="$(cd "$(dirname "$0")" && pwd)"
sortie="${1:-$ici/results}"
mkdir -p "$sortie"
if ! docker info >/dev/null 2>&1; then
  nohup setsid dockerd >"$sortie/dockerd.log" 2>&1 </dev/null &
  timeout 60 bash -c 'until docker info >/dev/null 2>&1; do sleep 1; done'
fi
if pgrep -f "banc.py campagne" >/dev/null; then
  echo "campagne déjà en cours"; exit 0
fi
k3d cluster delete banc >/dev/null 2>&1 || true
cd "$ici"
nohup setsid uv run --project "$ici/../.." python banc.py campagne --sortie "$sortie" \
  >>"$sortie/campagne.log" 2>&1 </dev/null &
echo "campagne lancée (pid $!), journal : $sortie/campagne.log"

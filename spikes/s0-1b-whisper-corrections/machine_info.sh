#!/usr/bin/env bash
# Écrit la description de la machine, du code et des blocs audio dans le fichier donné.
# Usage : ./machine_info.sh <fichier>   (variable GIT_COMMIT déjà exportée)
set -euo pipefail
{
  echo "git_commit: $GIT_COMMIT"
  echo "date_utc: $(date -u +%Y-%m-%dT%H:%M:%S.%3NZ)"
  echo "boot_utc: $(uptime -s)"
  echo "nproc: $(nproc)"
  lscpu | grep -E "Model name|Thread\(s\) per core|Core\(s\) per socket|Socket\(s\)"
  free -b | head -2
  for v in blocks/*/; do
    echo "blocks $(basename "$v"): $(cat "$v"block_*.wav | sha256sum | cut -d' ' -f1)"
  done
} > "$1"

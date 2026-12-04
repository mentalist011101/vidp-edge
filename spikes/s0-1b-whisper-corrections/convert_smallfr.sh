#!/usr/bin/env bash
# S0-1 bis — Convertit le small affiné en français en CTranslate2 int8 pour faster-whisper.
# Usage : ./convert_smallfr.sh [dossier de sortie]   (défaut : models/smallfr-ct2-int8, hors Git)
# Demande torch et transformers (voir requirements-convert.txt), dans un environnement séparé.
set -euo pipefail
cd "$(dirname "$0")"
REPO=bofenghuang/whisper-small-cv11-french
REV=83d7df2928fb2218721c543dcc0be29ef8db2f96   # commit épinglé (licence Apache-2.0)
OUT="${1:-models/smallfr-ct2-int8}"
SRC="$(mktemp -d)"
trap 'rm -rf "$SRC"' EXIT

python - "$REPO" "$REV" "$SRC" <<'PY'
import sys
from huggingface_hub import snapshot_download
from transformers import WhisperTokenizerFast
repo, rev, dst = sys.argv[1:]
snapshot_download(repo, revision=rev, local_dir=dst,
                  allow_patterns=["*.json", "*.txt", "pytorch_model.bin"],
                  ignore_patterns=["results_*/*"])
# faster-whisper attend un tokenizer.json, absent du dépôt : on le génère depuis ses fichiers.
WhisperTokenizerFast.from_pretrained(dst).save_pretrained(dst)
PY

rm -rf "$OUT"
ct2-transformers-converter --model "$SRC" --output_dir "$OUT" --quantization int8 \
  --copy_files tokenizer.json preprocessor_config.json
echo "$REPO@$REV" > "$OUT/SOURCE"
sha256sum "$OUT/model.bin" | tee "$OUT/model.bin.sha256"

#!/bin/bash
#SBATCH -J psdb_setup_ocr
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 01:00:00
#SBATCH -c 4
#SBATCH --mem=16G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# One-time setup of the Russian OCR: Tesseract 5 from conda-forge (CPU only) in its own small env, and the 'best' LSTM language
# models for Russian and English from the official tesseract-ocr/tessdata_best repository (public, about 15 MB each).
#   env:      /path/to/conda_envs/ocr      (work, not scratch: no 90-day purge; a few thousand files)
#   models:   $DATA/models/tessdata
# Idempotent: nothing is reinstalled when the binary and the models exist. The psdb env is not touched (ocr_ru.py runs in it and only
# needs the tesseract binary from PATH). Needs internet on the compute node (true since 2026-10-08).
source /path/to/psdb/hpc/common.sh
space_guard
set -o pipefail
OCR_ENV=/path/to/conda_envs/ocr
TESSDATA="$DATA/models/tessdata"
mkdir -p "$TESSDATA"

# 1. an installer: mamba / micromamba / conda when the system has one, else the official static micromamba binary
MM=""
for c in mamba micromamba conda; do
  if command -v "$c" >/dev/null 2>&1; then MM="$(command -v "$c")"; break; fi
done
if [ -z "$MM" ]; then
  mkdir -p "$DATA/tools"
  curl -fsSL https://micro.mamba.pm/api/micromamba/linux-64/latest | tar -xj -C "$DATA/tools" bin/micromamba || { echo "SETUP_FAILED: no installer"; exit 1; }
  MM="$DATA/tools/bin/micromamba"
fi
echo "installer: $MM"
export MAMBA_ROOT_PREFIX="$DATA/tools/mamba_root"
if [ ! -x "$OCR_ENV/bin/tesseract" ]; then
  "$MM" create -y -p "$OCR_ENV" --override-channels -c conda-forge "tesseract>=5" || { echo "SETUP_FAILED: env creation"; exit 1; }
fi

# 2. language data
for L in rus eng osd; do
  if [ ! -s "$TESSDATA/$L.traineddata" ]; then
    curl -fsSL -o "$TESSDATA/$L.traineddata" "https://github.com/tesseract-ocr/tessdata_best/raw/main/$L.traineddata" || { echo "SETUP_FAILED: $L.traineddata"; exit 1; }
  fi
done
ls -la "$TESSDATA"

# 3. check
export PATH="$OCR_ENV/bin:$PATH" TESSDATA_PREFIX="$TESSDATA"
tesseract --version 2>&1 | head -3
tesseract --list-langs
if tesseract --list-langs 2>&1 | grep -qx rus; then echo "SETUP_OK rus"; else echo "SETUP_FAILED: rus not listed"; exit 1; fi
space_guard

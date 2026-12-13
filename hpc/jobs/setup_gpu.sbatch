#!/bin/bash
#SBATCH -J psdb_setup_gpu
#SBATCH -A perm_ag_coas.perm_ag_coas
#SBATCH -p smp
#SBATCH --qos=12h
#SBATCH -t 06:00:00
#SBATCH -c 8
#SBATCH --mem=48G
#SBATCH -o /path/to/psdb_data/logs/%x_%j.out
# Downloads the screening model once and pulls the vLLM container as ONE .sif file (one inode on scratch).
source /path/to/psdb/hpc/common.sh
space_guard
module load apptainer/1.3.6
set -o pipefail
# 1. model weights (public, Apache-2.0), about 65 GB
"$PY" - <<'EOF'
import os
from huggingface_hub import snapshot_download
p = snapshot_download("Qwen/Qwen3-32B", local_dir=os.path.join(os.environ["DATA"], "models", "Qwen3-32B"),
                      allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model", "*.jinja"])
print("MODEL_OK", p)
EOF
# 2. vLLM container: first tag that pulls wins; the chosen tag is recorded
for tag in v0.11.0 v0.10.2 v0.10.1.1 v0.9.2; do
  if apptainer pull --force "$VLLM_SIF" "docker://vllm/vllm-openai:$tag"; then
    echo "$tag" > "$DATA/containers/vllm_tag.txt"; echo "CONTAINER_OK $tag"; break
  fi
done
du -sh "$DATA/models/Qwen3-32B" "$VLLM_SIF"
space_guard

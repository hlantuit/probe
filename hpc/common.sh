# Shared settings for every PSDB job on Albedo. Source it at the top of each sbatch script.
export PSDB=/path/to/psdb                 # code, inventories, database, summaries
export DATA=/path/to/psdb_data              # bulky, re-fetchable data (90-day purge on access time)
export PY=/path/to/conda_envs/psdb/bin/python
export VLLM_SIF=$DATA/containers/vllm.sif
export HF_HOME=$DATA/models/hf_home
export APPTAINER_CACHEDIR=$DATA/containers/cache
export APPTAINER_TMPDIR=$DATA/containers/tmp
export MAILTO=contact@example.org
mkdir -p "$DATA"/{pdf,text,models,containers/cache,containers/tmp,logs} "$PSDB"/hpc/out

# Stop before a quota fills up: work at 90 % (bytes or files), scratch at 85 %. Writes the quota
# snapshot into $PSDB/hpc/out/quota_<job>.json so every job summary carries it.
space_guard() {
  "$PY" "$PSDB/hpc/space_guard.py" --tag "${SLURM_JOB_NAME:-manual}_${SLURM_JOB_ID:-0}" || {
    echo "SPACE GUARD: quota threshold reached, stopping cleanly"; exit 3; }
}

# Jobs that read the copied agent data wait until the transfer to scratch has been verified.
wait_for_transfer() {
  for i in $(seq 1 240); do [ -f "$DATA/data/.transfer_verified" ] && return 0; sleep 60; done
  echo "transfer marker missing after 4 h, stopping"; exit 4
}

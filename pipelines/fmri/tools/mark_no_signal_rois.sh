#!/bin/bash
#SBATCH --job-name=mark_no_signal
#SBATCH --cpus-per-task=1
#SBATCH --mem=16G
#SBATCH --time=04:00:00
# Bring step-2 outputs written before 2026-11-01 in line with the no-signal ROI rule (see tools/mark_no_signal_rois.py),
# then run steps 3 + 4 again. From a login node:
#   DATA_ROOT=$SCRATCH/MyStudy bash tools/mark_no_signal_rois.sh            # array over all runs, then fd_aggregate
#   DATA_ROOT=... RUNS_PER_TASK=200 AGGREGATE=0 bash tools/mark_no_signal_rois.sh
#       fMRIPrep outputs already deleted: BOLD + confounds come from the Box functional session tars; AGGREGATE=mat runs
#       step 4 only (step 3 needs the confounds folder)
# Each task reads every BOLD of its runs once (about 10-20 s per run); RUNS_PER_TASK (default 100) keeps tasks >= 10 min.
#   DATA_ROOT=... DRY_RUN=1 bash tools/mark_no_signal_rois.sh     # show what would be submitted, submit nothing
set -euo pipefail
if [ -n "${SLURM_ARRAY_TASK_ID:-}" ]; then   # inside the array task
  : "${CODE_ROOT:?}" "${N_TASKS:?}"
  source "$CODE_ROOT/config.sh"; source "$CODE_ROOT/pyenv.sh"
  export PYTHONUNBUFFERED=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
  exec python3 "$CODE_ROOT/tools/mark_no_signal_rois.py" --roi-dir "$ROI_DIR" --fmriprep-dir "$FMRIPREP_DIR" \
    --atlas-dir "$ATLAS_DIR" --task-id "$SLURM_ARRAY_TASK_ID" --n-tasks "$N_TASKS" ${BOLD_TARS:+--bold-tars "$BOLD_TARS"}
fi
CODE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$CODE_ROOT/config.sh"
RUNS_PER_TASK="${RUNS_PER_TASK:-100}"
AGGREGATE="${AGGREGATE:-1}"
N_RUNS=$(ls "$ROI_DIR"/AAL116/ 2>/dev/null | grep -c "_roi_ts_AAL116.csv$" || true)
[ "$N_RUNS" -gt 0 ] || { echo "no step-2 outputs in $ROI_DIR/AAL116"; exit 1; }
N_TASKS=$(( (N_RUNS + RUNS_PER_TASK - 1) / RUNS_PER_TASK ))
if [ "${DRY_RUN:-0}" = "1" ]; then
  case "$AGGREGATE" in 1) AG="then fd_aggregate (steps 3 + 4)" ;; mat) AG="then aggregate_roi_fc (step 4 only)" ;; *) AG="no aggregation" ;; esac
  echo "DRY_RUN: would submit mark_no_signal array: $N_RUNS runs in $N_TASKS tasks on $PARTITION, $AG"
  echo "  ROI_DIR=$ROI_DIR  FMRIPREP_DIR=$FMRIPREP_DIR${BOLD_TARS:+  BOLD_TARS=$BOLD_TARS}"
  exit 0
fi
mkdir -p "$LOG_DIR"
J=$(sbatch --parsable -p "$PARTITION" --requeue --array=0-$((N_TASKS - 1)) -o "$LOG_DIR/%x_%A_%a.out" \
  --export=ALL,DATA_ROOT="$DATA_ROOT",CODE_ROOT="$CODE_ROOT",N_TASKS="$N_TASKS" "$CODE_ROOT/tools/mark_no_signal_rois.sh")
echo "mark_no_signal array $J: $N_RUNS runs in $N_TASKS tasks"
case "$AGGREGATE" in
  1)   A=$(cd "$CODE_ROOT/04_aggregate" && sbatch --parsable --dependency=afterok:$J -p "$PARTITION" --requeue -o "$LOG_DIR/%x_%j.out" \
         --export=ALL,DATA_ROOT="$DATA_ROOT" fd_aggregate.sbatch); echo "steps 3 + 4 (fd_aggregate) job $A after $J" ;;
  mat) A=$(cd "$CODE_ROOT/04_aggregate" && sbatch --parsable --dependency=afterok:$J -p "$PARTITION" --requeue -o "$LOG_DIR/%x_%j.out" \
         --export=ALL,DATA_ROOT="$DATA_ROOT" aggregate_roi_fc.sbatch); echo "step 4 (aggregate_roi_fc) job $A after $J" ;;
esac

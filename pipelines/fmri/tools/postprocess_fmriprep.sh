#!/bin/bash
# Post-process an EXISTING fMRIPrep output (made by someone else, or earlier) with steps 2-4, after checking it.
# Run from a login node (it only reads headers and submits jobs):
#   DATA_ROOT=$SCRATCH/MyStudy SRC_FMRIPREP=/path/to/their/fmriprep [TASKS=rest] DRY_RUN=1 bash tools/postprocess_fmriprep.sh
#   DATA_ROOT=$SCRATCH/MyStudy SRC_FMRIPREP=/path/to/their/fmriprep [TASKS=rest] bash tools/postprocess_fmriprep.sh
# 1. tools/check_fmriprep_output.py on SRC_FMRIPREP (report $DATA_ROOT/fmriprep_check.tsv) decides:
#      step2   BOLD in MNI152NLin6Asym res-2: a link view of the selected runs is built in $FMRIPREP_DIR (source untouched)
#      step7   BOLD only in MNI152NLin2009cAsym: step 7 converts the selected runs into $FMRIPREP_DIR (array job)
#      rerun / blocked: stop with the reason (rerun fMRIPrep from raw data, or fix the problems first)
# 2. steps 2 (ROI/FC, 13 atlases), 3 (mean FD) and 4 (.mat) are submitted; after step 7 they are submitted by a small
#    launcher job that waits for the conversion (afterok).
# The source must contain *_desc-preproc_bold.nii.gz + *_desc-confounds_timeseries.tsv per run; ROI time series alone
# cannot be used. No anatomy products (steps 5-6b) come out of this path. One submission per DATA_ROOT at a time.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/config.sh"
STAGE="${STAGE:-check}"
DRY_RUN="${DRY_RUN:-0}"
TASKS="${TASKS:-}"
mkdir -p "$DATA_ROOT" "$LOG_DIR" "$LIST_DIR" "$FMRIPREP_DIR"
source "$ROOT/pyenv.sh"

submit_post() {   # steps 2 -> 3 and 4, reading $FMRIPREP_DIR (markers written by the view or by step 7)
  export REQUIRE_SESSION_MARKER=1
  local out ids d2
  out="$(cd "$ROOT/02_denoise_roi_fc" && bash submit_roi_fc.sh)"; echo "$out"
  ids="$(echo "$out" | sed -n 's/.*-> job \([0-9]*\)$/\1/p' | paste -sd:)"
  d2=""; [ -n "$ids" ] && d2="--dependency=afterany:$ids"
  local mj aj
  # steps 3 + 4 in one job
  mj=$(cd "$ROOT/04_aggregate" && sbatch --parsable $d2 -p "$PARTITION" --requeue -t 12:00:00 -o "$LOG_DIR/%x_%j.out" --export=ALL,DATA_ROOT="$DATA_ROOT",FMRIPREP_DIR="$FMRIPREP_DIR" fd_aggregate.sbatch)
  aj=$mj
  echo "$(date '+%F %T') step2 ${ids:-none} mean_fd $mj aggregate $aj" >> "$LIST_DIR/postprocess_jobs.txt"
  echo "step 2 jobs: ${ids:-none}; mean_fd $mj; aggregate $aj"
}

if [ "$STAGE" = "post" ]; then submit_post; exit 0; fi

: "${SRC_FMRIPREP:?Set SRC_FMRIPREP=<existing fMRIPrep output folder>}"
LOCK="$DATA_ROOT/.postprocess_lock"
mkdir "$LOCK" 2>/dev/null || { echo "Another postprocess submission for $DATA_ROOT is in progress ($LOCK)." >&2; exit 1; }
trap 'rm -rf "$LOCK"' EXIT
# never start twice: refuse while an earlier conversion or step-2 job of this DATA_ROOT is still queued
for f in "$LIST_DIR/space_convert_jobs.txt" "$LIST_DIR/postprocess_jobs.txt"; do
  [ -s "$f" ] || continue
  for j in $(grep -o '[0-9]\{6,\}' "$f" | sort -u); do
    if squeue -h -j "$j" -o '%i' 2>/dev/null | grep -q "^$j"; then
      echo "Job $j of an earlier postprocess run for $DATA_ROOT is still queued; wait for it (see $f)." >&2; exit 1; fi
  done
done

TASK_ARGS=(); [ -n "$TASKS" ] && TASK_ARGS=(--tasks $TASKS)
set +e
python3 "$ROOT/tools/check_fmriprep_output.py" "$SRC_FMRIPREP" ${TASK_ARGS[@]+"${TASK_ARGS[@]}"} --report "$DATA_ROOT/fmriprep_check.tsv" | tee "$DATA_ROOT/fmriprep_check.txt"
set -e
DECISION="$(sed -n 's/^DECISION *: \([a-z0-9]*\).*/\1/p' "$DATA_ROOT/fmriprep_check.txt")"
case "$DECISION" in
  step2|step7) ;;
  rerun) echo "Stop: no usable output space; rerun fMRIPrep from the raw data (tools/run_all.sh)." >&2; exit 2 ;;
  *) echo "Stop: the check found problems (see $DATA_ROOT/fmriprep_check.txt); resolve them first." >&2; exit 3 ;;
esac
if [ "$DRY_RUN" = "1" ]; then echo "DRY_RUN=1: decision $DECISION, nothing built or submitted."; exit 0; fi

if [ "$DECISION" = "step2" ]; then
  python3 "$ROOT/tools/make_fmriprep_view.py" --src "$SRC_FMRIPREP" --dst "$FMRIPREP_DIR" ${TASK_ARGS[@]+"${TASK_ARGS[@]}"}
  submit_post
else
  out="$(cd "$ROOT/07_space_to_nlin6" && SRC_FMRIPREP="$SRC_FMRIPREP" TASKS="$TASKS" bash submit_space_convert.sh)"; echo "$out"
  CJ="$(echo "$out" | sed -n 's/^Submitted space_convert array \([0-9]*\).*/\1/p')"
  [ -n "$CJ" ] || { echo "step 7 submitted nothing; stop." >&2; exit 1; }
  LJ=$(sbatch --parsable --dependency=afterok:"$CJ" --job-name=postprocess_launch -p "${LAUNCHER_PARTITION:-normal}" --requeue \
       -t 01:00:00 -c 1 --mem=2G -o "$LOG_DIR/%x_%j.out" \
       --export=ALL,STAGE=post,DATA_ROOT="$DATA_ROOT",FMRIPREP_DIR="$FMRIPREP_DIR",PARTITION="$PARTITION" --wrap "bash $ROOT/tools/postprocess_fmriprep.sh")
  echo "$(date '+%F %T') convert $CJ launcher $LJ" >> "$LIST_DIR/postprocess_jobs.txt"
  echo "step 7 array $CJ; launcher $LJ submits steps 2-4 when the conversion has succeeded"
fi

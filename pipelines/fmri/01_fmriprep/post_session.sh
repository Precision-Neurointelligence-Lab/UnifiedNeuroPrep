#!/bin/bash
# Post-processing of one finished per-session fMRIPrep run (called by fmriprep_array.sbatch and finish_sessions.sbatch):
#   $FMRIPREP_DIR/sub-X/ses-Y (+ figures)       the layout step 2 reads
#   $FS_MIN_DIR/<tag>/{stats,mri/*.mgz}          FreeSurfer stats + orig/T1/brainmask/brain/aseg/aparc+aseg/wmparc
#   $TAR_DIR/<tag>.tar.gz                        whole session output (source of the Box anat tars)
# then the done marker $FMRIPREP_DIR/<tag>.html, then removes the run and work dirs. Idempotent: a session with a
# marker is only cleaned. usage: DATA_ROOT=... bash post_session.sh <sub> <ses>
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/../config.sh"
SUB="${1:?sub}"; SES="${2:?ses}"; TAG="sub-${SUB}_ses-${SES}"
OUT="$SES_OUT_DIR/$TAG"; WORK="$FMRIPREP_WORK/$TAG"
if [ -e "$FMRIPREP_DIR/$TAG.html" ]; then rm -rf -- "$OUT" "$WORK"; echo "already done $TAG"; exit 0; fi
{ [ -e "$OUT/sub-$SUB.html" ] || [ -e "$OUT/sub-${SUB}_anat.html" ] || [ -e "$OUT/sub-${SUB}_ses-${SES}.html" ]; } \
  || { echo "no fMRIPrep report in $OUT" >&2; exit 1; }
FS="$OUT/sourcedata/freesurfer/sub-${SUB}_ses-${SES}"            # fMRIPrep >= 25.2 with session tracking
[ -d "$FS" ] || FS="$OUT/sourcedata/freesurfer/sub-$SUB"
# recon-all.done alone is no proof (tools/fs_status.py): FreeSurfer writes it on failure too, and fMRIPrep's earlier
# recon-all calls leave one behind. A session whose FreeSurfer failed gets no done marker, so later batches rerun it.
NO_FS=0; no_fs_session "$SUB" "$SES" && NO_FS=1   # run with --fs-no-reconall on purpose (config.sh, no_freesurfer_sessions.tsv)
if [ "$NO_FS" = 0 ]; then
  FS_STATE="$(python3 "$SCRIPT_DIR/../tools/fs_status.py" "$FS" | cut -f2)" || true
  [ "$FS_STATE" = "ok" ] || { echo "FreeSurfer not finished in $FS: ${FS_STATE:-fs_status.py gave no answer}" >&2; exit 1; }
fi
echo "[$(date)] post-processing $TAG"
mkdir -p "$FMRIPREP_DIR/sub-$SUB/figures" "$FS_MIN_DIR" "$TAR_DIR"
rm -rf -- "$FMRIPREP_DIR/sub-$SUB/ses-$SES"
cp -r "$OUT/sub-$SUB/ses-$SES" "$FMRIPREP_DIR/sub-$SUB/"
cp "$OUT/sub-$SUB/figures/"* "$FMRIPREP_DIR/sub-$SUB/figures/" 2>/dev/null || true
[ -f "$FMRIPREP_DIR/dataset_description.json" ] || cp "$OUT/dataset_description.json" "$FMRIPREP_DIR/"
if [ "$NO_FS" = 0 ]; then
  FM="$FS_MIN_DIR/$TAG"; mkdir -p "$FM/mri"; cp -r "$FS/stats" "$FM/"; cp "$FS/scripts/recon-all.done" "$FM/"
  for v in orig.mgz T1.mgz brainmask.mgz brain.mgz aseg.mgz aparc+aseg.mgz wmparc.mgz; do
    if [ -f "$FS/mri/$v" ]; then cp "$FS/mri/$v" "$FM/mri/"; fi
  done
else
  echo "$TAG: processed without FreeSurfer (no_freesurfer_sessions.tsv): no freesurfer_min, no FreeSurfer tables"
fi
# TAR_EXCLUDE_BOLD=1 (studies with long runs and little disk, e.g. 4 x 1200 volumes = 15 GB per session): the tar leaves
# out the preprocessed BOLD, which then exists once, in $FMRIPREP_DIR (what step 2 reads); step 6 puts it back into
# the Box func tar from there. Default 0: the tar holds the whole session output.
BOLD_EXCL="--exclude=$TAG/.slurm_task"
[ "${TAR_EXCLUDE_BOLD:-0}" = "1" ] && BOLD_EXCL="--exclude=*_desc-preproc_bold.nii.gz"
# A session imported from an fMRIPrep output made elsewhere (tools/import_fmriprep.py, marker .imported) is a tree of
# links to that output: the tar follows the links (-h) and leaves the preprocessed BOLD at the source, where
# $FMRIPREP_DIR links to it.
DEREF=""
if [ -e "$OUT/.imported" ]; then DEREF="-h"; BOLD_EXCL="--exclude=*_desc-preproc_bold.nii.gz"; fi
tar -c${DEREF:+h}zf "$TAR_DIR/$TAG.tar.gz.part" -C "$SES_OUT_DIR" --exclude="$TAG/sourcedata/freesurfer/fsaverage" \
  --exclude="$TAG/.slurm_task" --exclude="$TAG/.imported" "$BOLD_EXCL" "$TAG"
mv "$TAR_DIR/$TAG.tar.gz.part" "$TAR_DIR/$TAG.tar.gz"
touch "$FMRIPREP_DIR/$TAG.html"   # marker before cleanup: a preemption during rm only leaves disk to free
rm -rf -- "$OUT" "$WORK"
echo "[$(date)] done $TAG"

# Per-session post-processing right away, in the same allocation (user decision 2026-10-28): the session's T1 export
# (step 5) and ROI/FC for all atlases (step 2) run here, so that only dataset-level work (FreeSurfer table, mean FD,
# .mat aggregation, Box staging) is left when the last fMRIPrep task ends. Both skip existing outputs and never undo
# the session (the marker is already written); anything that fails here is filled by run_all.sh / submit_post_all.sh.
# IN_TASK_POST=0 switches it off. The ROI step is restricted to this session (ROI_ONLY_SESSION).
if [ "${IN_TASK_POST:-1}" = "1" ]; then
  (
    set +e
    source "$SCRIPT_DIR/../pyenv.sh"
    NT="${SLURM_CPUS_PER_TASK:-1}"
    export PYTHONUNBUFFERED=1 OMP_NUM_THREADS="$NT" OPENBLAS_NUM_THREADS="$NT" MKL_NUM_THREADS="$NT"
    echo "[$(date)] in-task post-processing $TAG: T1 export"
    python3 "$SCRIPT_DIR/../05_smri/export_fs_volume.py" --data-root "$DATA_ROOT" --name brain --out-dir "$T1_DIR" --sessions "$TAG" --task-id 0 --n-tasks 1 \
      || echo "[$(date)] T1 export failed for $TAG (will be redone by step 5)" >&2
    if ls "$FMRIPREP_DIR/sub-$SUB/ses-$SES/func/"*_desc-preproc_bold.nii.gz >/dev/null 2>&1; then
      echo "[$(date)] in-task post-processing $TAG: ROI/FC"
      SD="$ROI_DIR/mean_fd_chunks/in_task/$TAG"; mkdir -p "$SD"
      echo "sub-$SUB" > "$SD/subject.txt"
      ROI_ONLY_SESSION="ses-$SES" python3 "$SCRIPT_DIR/../02_denoise_roi_fc/run_roi_chunk.py" --subject-list "$SD/subject.txt" --fmriprep-dir "$FMRIPREP_DIR" \
        --atlas-dir "$ATLAS_DIR" --out-dir "$ROI_DIR" --summary-dir "$SD" --task-id 0 --n-tasks 1 \
        || echo "[$(date)] ROI/FC failed for $TAG (will be redone by step 2)" >&2
    fi
    echo "[$(date)] in-task post-processing finished for $TAG"
  )
fi

# SDC fallback check (SDC_FALLBACK, config.sh; sessions with a field map only): the SDC edge score of every run,
# judged against the sessions finished so far. The verdict is provisional (watch / flag / ok, for the daily check):
# the post stage of run_all decides against the whole dataset (01_fmriprep/sdc_fallback_submit.sh). Never undoes the
# session; when it fails here, the post stage scores the session itself.
if [ "${SDC_FALLBACK:-1}" != "0" ] && [ -f "$SCRIPT_DIR/sdc_fallback.py" ] \
   && ls "$FMRIPREP_DIR/sub-$SUB/figures/${TAG}_"*desc-fmapCoreg_bold.svg >/dev/null 2>&1; then
  ( set +e; source "$SCRIPT_DIR/../pyenv.sh" > /dev/null 2>&1
    PL_CODE_ROOT="$SCRIPT_DIR/.." python3 "$SCRIPT_DIR/sdc_fallback.py" check --tag "$TAG" --data-root "$DATA_ROOT" \
      --bids "$BIDS_DIR" --fmriprep-dir "$FMRIPREP_DIR" ) || echo "[$(date)] SDC fallback check failed for $TAG (the post stage scores it)" >&2
fi

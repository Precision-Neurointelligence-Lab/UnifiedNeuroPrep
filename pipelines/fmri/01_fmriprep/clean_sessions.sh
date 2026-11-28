#!/bin/bash
# Remove every output of the listed sessions so they can be rerun from scratch, e.g. after an input fix that
# reached sessions which had already started. End all their Slurm tasks first, and keep what can be reused
# (a session tar with a complete run is worth more than a clean slate).
#   DATA_ROOT=$SCRATCH/MyStudy bash clean_sessions.sh <list: "sub ses" per line>
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/../config.sh"
LIST="${1:?list}"; n=0; none=0
while read -r sub ses _; do
  [ -n "${ses:-}" ] || continue
  sub="${sub#sub-}"; ses="${ses#ses-}"   # accept "sub-X ses-Y" too (a "ses-01" once produced sub-X_ses-ses-01 and cleaned nothing)
  tag="sub-${sub}_ses-${ses}"
  found=0
  for p in "$SES_OUT_DIR/$tag" "$FMRIPREP_WORK/$tag" "$FILTER_DIR/$tag.json" "$FS_MIN_DIR/$tag" "$TAR_DIR/$tag.tar.gz" \
           "$FMRIPREP_DIR/$tag.html" "$FMRIPREP_DIR/sub-$sub/ses-$ses" "$T1_DIR/${tag}_desc-brain_T1w.nii.gz" \
           "$T1_DIR/${tag}_desc-brain_T1w.json" "$DATA_ROOT/smri_mni/sessions/$tag"; do
    case "$p" in "$DATA_ROOT"/*) ;; *) echo "refusing $p (outside DATA_ROOT)" >&2; exit 1 ;; esac
    if [ -e "$p" ]; then rm -rf -- "$p"; found=1; fi
  done
  rm -f -- "$FMRIPREP_DIR/sub-$sub/figures/${tag}_"* "$ROI_DIR"/*/"${tag}_"*
  # step 8 skips a session with smri_mni/sessions/<tag>/done, so a rerun session kept its old MNI T1 and ROI volumes
  # (found 2026-11-14): its done folder (above) and its MNI T1 go too
  rm -f -- "$DATA_ROOT/smri_mni/mni_t1/${tag}_"*
  # step 3 keeps one row per run in roi_run_summary.csv and rebuilds from it: drop the session's rows too, otherwise
  # the delivered run summary still lists runs that are gone from the .mat files (ExampleStudy 2026-11-06)
  rs="$ROI_DIR/roi_run_summary.csv"
  if [ -f "$rs" ] && grep -q "^${tag}_" "$rs"; then grep -v "^${tag}_" "$rs" > "$rs.tmp.$$" || true; mv -f "$rs.tmp.$$" "$rs"; fi
  # The automatic QC keeps finished sessions in box_work/auto_qc_parts and skips them on the next scan: drop this
  # session's record too, otherwise the QC of a rerun session keeps showing the old outputs (Dallas 2026-11-02,
  # ExampleStudy 2026-11-05).
  for q in "$DATA_ROOT"/box_work/auto_qc_parts/part_*.jsonl; do
    [ -f "$q" ] || continue
    if grep -q "\"session\": *\"$tag\"" "$q"; then
      grep -v "\"session\": *\"$tag\"" "$q" > "$q.tmp.$$" || true; mv -f "$q.tmp.$$" "$q"
    fi
  done
  # the anatomy manifest scan summary of the session (box_work/anat_manifests_parts/<tag>.json): since 2026-11-11 the
  # merge keeps summaries of sessions whose tars were freed, so a rerun session must lose its old one
  rm -f -- "$DATA_ROOT/box_work/anat_manifests_parts/$tag.json"
  if [ "$found" = 1 ]; then n=$((n + 1)); else none=$((none + 1)); echo "nothing found for $tag" >&2; fi
done < "$LIST"
msg="cleaned $n sessions"; [ "$none" -gt 0 ] && msg="$msg; $none listed sessions had no outputs (check the list: <sub> <ses> per line)"
echo "$msg"

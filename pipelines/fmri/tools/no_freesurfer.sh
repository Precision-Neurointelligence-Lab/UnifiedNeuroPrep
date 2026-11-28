#!/bin/bash
# Mark sessions to be processed WITHOUT FreeSurfer (a person's decision, e.g. FreeSurfer fails or hangs on large
# lesions): appends them to $DATA_ROOT/no_freesurfer_sessions.tsv, which fmriprep_array.sbatch (adds --fs-no-reconall),
# post_session.sh and finish_sessions.py read (config.sh no_fs_session). Then clean and rerun the sessions:
#   DATA_ROOT=.. bash tools/no_freesurfer.sh <list> "<reason>"        # list: "<sub> <ses>" per line
#   DATA_ROOT=.. APPLY=1 bash 01_fmriprep/rerun_sessions.sh <list>    # cancel + clean their old outputs
#   DATA_ROOT=.. BIDS_DIR=.. bash tools/run_all.sh                    # submits them again (with the flag)
# Such sessions have no FreeSurfer tables and no brain.mgz T1 (step 5 lists them; FALLBACK_FMRIPREP=1 builds a
# substitute T1); record them in the dataset's known issues.
set -euo pipefail
: "${DATA_ROOT:?}"; LIST="${1:?list}"; REASON="${2:?reason}"
OUTF="$DATA_ROOT/no_freesurfer_sessions.tsv"
n=0
while read -r S E _; do
  [ -n "${S:-}" ] || continue
  S="${S#sub-}"; E="${E#ses-}"
  if [ -s "$OUTF" ] && awk -v s="$S" -v e="$E" '$1==s && $2==e {f=1} END{exit !f}' "$OUTF"; then continue; fi
  printf '%s\t%s\t%s\t%s\n' "$S" "$E" "$REASON" "$(date +%F)" >> "$OUTF"; n=$((n + 1))
done < "$LIST"
echo "$n session(s) added to $OUTF ($(wc -l < "$OUTF") in total)"

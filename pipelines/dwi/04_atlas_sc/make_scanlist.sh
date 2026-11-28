#!/bin/bash
# Build the step-04 scan list from the sessions config: one row per config row (same order, so array index = config
# row), with the full path of every input. Called by submit_atlas_sc.sh; can also be run alone:
#   bash make_scanlist.sh <sessions.tsv> [out.tsv]
# Columns: sub ses dwiref mask xfm fib trk tck sift out
#   xfm        QSIPrep from-MNI152NLin2009cAsym_to-ACPC transform
#   fib / trk  QSIRecon dsi_studio_gqi fib and streamlines (the trk lives in the QSIRecon work directory)
#   tck / sift QSIRecon MRtrix streamlines (work directory) and SIFT2 weights
# A pipeline whose QSIRecon outputs are not complete yet gets "-" in its columns and is skipped for that scan;
# rerun submit_atlas_sc.sh once it is complete.
# ROWS=1,3 (relay, run_all.sh): only those rows are checked on disk; the other rows keep their place with "-" in the
# fib, trk, tck and sift columns, so a relay decision does not look at every scan of the dataset (2026-11-06).
set -euo pipefail
CONFIG=$(readlink -f "${1:?usage: bash make_scanlist.sh <sessions.tsv> [out.tsv]}")
PIPE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
. "$PIPE/lib/common.sh"
DS=$(dataset_name "$CONFIG")
OUTLIST=${2:-$SCANLIST_DIR/$DS.tsv}
OUTROOT=${ATLAS_SC_ROOT:-$ATLAS_SC_BASE/$DS$SC_SUFFIX}   # FIVETT=fsl -> <DATASET>_fsl
mkdir -p "$(dirname "$OUTLIST")"
{
  printf 'sub\tses\tdwiref\tmask\txfm\tfib\ttrk\ttck\tsift\tout\n'
  r=0
  while IFS= read -r line; do
    r=$((r + 1)); set_row "$line"
    D=$BASE/qsiprep/sub-$SUB/ses-$SES/dwi
    DWIREF=$D/${PRE}_dwiref.nii.gz; MASK=$D/${PRE}_desc-brain_mask.nii.gz
    XFM=$BASE/qsiprep/sub-$SUB/anat/sub-${SUB}_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5
    FIB=-; TRK=-; TCK=-; SIFT=-
    if ! in_rows "$r"; then
      printf '%s\t' "$SUB" "$SES" "$DWIREF" "$MASK" "$XFM" - - - -; printf '%s\n' "$OUTROOT/sub-$SUB/ses-$SES"; continue
    fi
    resolve_pre   # acq-/run- entities kept by QSIPrep (lib/common.sh)
    DWIREF=$D/${PRE}_dwiref.nii.gz; MASK=$D/${PRE}_desc-brain_mask.nii.gz
    if dsi_done; then
      FIB=$(compgen -G "$BASE/qsirecon_out/$DSI_OUT_NAME/derivatives/*/sub-$SUB/ses-$SES/dwi/${PRE}_model-gqi_dwimap.fib.gz" | head -1)
      TRK=$(dsi_trk)
    fi
    # MR_OUT_NAMES: MRtrix output folders to look in, first complete one wins (run_all.sh sets it for datasets that mix
    # single- and multi-shell scans); default the one folder MR_OUT_NAME
    MR_KEEP=$MR_OUT_NAME
    for MR_OUT_NAME in ${MR_OUT_NAMES:-$MR_KEEP}; do
      if mr_done; then TCK=$(mr_tck); SIFT=$(mr_sift); break; fi
    done
    MR_OUT_NAME=$MR_KEEP
    printf '%s\t' "$SUB" "$SES" "$DWIREF" "$MASK" "$XFM" "${FIB:--}" "$TRK" "$TCK" "$SIFT"
    printf '%s\n' "$OUTROOT/sub-$SUB/ses-$SES"
  done < <(config_lines "$CONFIG")
} > "$OUTLIST.tmp"
mv "$OUTLIST.tmp" "$OUTLIST"
echo "$(n_rows "$OUTLIST") scans -> $OUTLIST"

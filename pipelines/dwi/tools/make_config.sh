#!/bin/bash
# Write the sessions config of a BIDS folder (called by run_all.sh; can be run alone on a login node):
#   bash tools/make_config.sh <BIDS_DIR> <DATA_ROOT> <config.tsv>
# One row per session folder (sub-*/ses-*) that has a DWI series and a T1w. base_dir = <DATA_ROOT>/ses-<ses>: one
# folder per session, shared by all subjects of that session (check_one_session_per_base).
# An existing config keeps its rows in the same order and new sessions are appended, because the Slurm array index is
# the row number and jobs of an earlier run may still be queued under it.
# Sessions left out (no DWI or no T1w) are listed in <config>_skipped.tsv.
set -euo pipefail
BIDS_DIR=$(readlink -f "${1:?usage: bash make_config.sh <BIDS_DIR> <DATA_ROOT> <config.tsv>}")
DATA_ROOT=$(readlink -m "${2:?DATA_ROOT missing}")
CONFIG=$(readlink -m "${3:?config path missing}")
SKIPPED=${CONFIG%.tsv}_skipped.tsv
[ -d "$BIDS_DIR" ] || { echo "BIDS folder not found: $BIDS_DIR"; exit 1; }
compgen -G "$BIDS_DIR/sub-*/ses-*" > /dev/null || {
  echo "no sub-*/ses-* folders in $BIDS_DIR: this pipeline needs session folders (put single-visit data in ses-1)"; exit 1; }
mkdir -p "$(dirname "$CONFIG")"

NEW=$(mktemp); trap 'rm -f "$NEW"' EXIT
printf 'sub\tses\treason\n' > "$SKIPPED"
for d in "$BIDS_DIR"/sub-*/ses-*/; do
  d=${d%/}; SES=${d##*/ses-}; s=${d%/ses-*}; SUB=${s##*/sub-}
  if ! compgen -G "$d/dwi/*_dwi.nii*" > /dev/null; then printf '%s\t%s\tno DWI\n' "$SUB" "$SES" >> "$SKIPPED"; continue; fi
  if ! compgen -G "$d/anat/*_T1w.nii*" > /dev/null; then printf '%s\t%s\tno T1w\n' "$SUB" "$SES" >> "$SKIPPED"; continue; fi
  printf '%s\t%s\t%s\t%s\n' "$SUB" "$SES" "$BIDS_DIR" "$DATA_ROOT/ses-$SES" >> "$NEW"
done

if [ -s "$CONFIG" ]; then
  other=$(awk -F'\t' -v b="$BIDS_DIR" 'NR > 1 && NF && $3 != b {print $3; exit}' "$CONFIG")
  [ -z "$other" ] || { echo "$CONFIG belongs to another BIDS folder ($other); choose another DS"; exit 1; }
  added=$(awk -F'\t' 'NR == FNR {if (FNR > 1) seen[$1 "\t" $2] = 1; next} !(($1 "\t" $2) in seen)' "$CONFIG" "$NEW" | tee -a "$CONFIG" | wc -l)
  echo "$CONFIG: $(awk 'NR > 1 && NF' "$CONFIG" | wc -l) sessions ($added new)"
else
  { printf 'sub\tses\tbids_dir\tbase_dir\n'; cat "$NEW"; } > "$CONFIG"
  echo "$CONFIG: $(awk 'NR > 1 && NF' "$CONFIG" | wc -l) sessions"
fi
n=$(awk 'NR > 1' "$SKIPPED" | wc -l)
[ "$n" = 0 ] || echo "$n session folders left out (no DWI or no T1w): $SKIPPED"

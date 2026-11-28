#!/bin/bash
# Write the fMRIPrep session list: "<subject> <session> <n_bold>" for every BIDS session that has a T1w, has no
# $FMRIPREP_DIR/sub-<S>_ses-<T>.html marker yet and is not in $DATA_ROOT/exclude_sessions.txt ("<sub> <ses> [reason]")
# or $DATA_ROOT/preflight_excluded.txt (sessions with a pre-flight ERROR, written by tools/run_all.sh).
# Sessions without BOLD get n_bold 0 (run --anat-only). Datasets without session folders are not supported here:
# use the lab's per-subject pipeline for them (one visit = one subject run).
set -euo pipefail
shopt -s nullglob
: "${BIDS_DIR:?}" "${FMRIPREP_DIR:?}" "${DATA_ROOT:?}" "${SESSION_LIST:?}"
SESSION_LIMIT="${SESSION_LIMIT:-0}"
EXCLUDE="$DATA_ROOT/exclude_sessions.txt"
PREFLIGHT_EXCLUDE="$DATA_ROOT/preflight_excluded.txt"
# the exclusion file of the other lab pipelines too (2026-11-14, common/row_lists.py format): EXCLUDED_SESSIONS=<file>,
# default $DATA_ROOT/config/<DS>_sessions_excluded.tsv; a TSV with sub + ses columns (other columns, e.g. reason, are
# kept for people) or lines "<sub> <ses> [reason]"; sub- / ses- prefixes optional. Read into the same check as
# exclude_sessions.txt (EXCLUDED_SESSIONS=none ignores it).
XF="${EXCLUDED_SESSIONS:-$DATA_ROOT/config/${DS:-$(basename "$DATA_ROOT")}_sessions_excluded.tsv}"
EXCLUDE2=""
if [ "$XF" != none ] && [ -s "$XF" ]; then
  EXCLUDE2=$(mktemp)
  awk -F'\t' 'NR == 1 {for (i = 1; i <= NF; i++) {if ($i == "sub") s = i; if ($i == "ses") e = i}; if (s && e) next}
    { if (s && e) {a = $s; b = $e} else {split($0, f, /[ \t]+/); a = f[1]; b = f[2]}
      sub(/^sub-/, "", a); sub(/^ses-/, "", b); if (a != "" && b != "" && a !~ /^#/) print a, b }' "$XF" > "$EXCLUDE2" || true
fi

mkdir -p "$(dirname "$SESSION_LIST")"
: > "$SESSION_LIST"
n_no_t1=0; n_done=0; n_excl=0; n_pfx=0
for sdir in "$BIDS_DIR"/sub-*/; do
  sub="$(basename "$sdir")"; sub="${sub#sub-}"
  for edir in "$sdir"ses-*/; do
    ses="$(basename "$edir")"; ses="${ses#ses-}"
    t1s=("$edir"anat/*_T1w.nii.gz)
    if [ "${#t1s[@]}" -eq 0 ]; then n_no_t1=$((n_no_t1 + 1)); continue; fi        # fMRIPrep needs a T1w
    if [ -f "$FMRIPREP_DIR/sub-${sub}_ses-${ses}.html" ]; then n_done=$((n_done + 1)); continue; fi
    if [ -f "$EXCLUDE" ] && grep -qE "^${sub} ${ses}( |$)" "$EXCLUDE"; then n_excl=$((n_excl + 1)); continue; fi
    if [ -n "${EXCLUDE2:-}" ] && grep -qE "^${sub} ${ses}( |$)" "$EXCLUDE2"; then n_excl=$((n_excl + 1)); continue; fi
    # sessions with a pre-flight ERROR of the last run_all.sh (tools/run_all.sh, 2026-11-14): left out until fixed
    if [ -f "$PREFLIGHT_EXCLUDE" ] && grep -qE "^${sub} ${ses}( |$)" "$PREFLIGHT_EXCLUDE"; then n_pfx=$((n_pfx + 1)); continue; fi
    bolds=("$edir"func/*_bold.nii.gz)
    printf '%s %s %s\n' "$sub" "$ses" "${#bolds[@]}" >> "$SESSION_LIST"
  done
done
if [ "$SESSION_LIMIT" -gt 0 ]; then
  head -n "$SESSION_LIMIT" "$SESSION_LIST" > "$SESSION_LIST.tmp" && mv "$SESSION_LIST.tmp" "$SESSION_LIST"
fi
[ -n "${EXCLUDE2:-}" ] && rm -f "$EXCLUDE2"
echo "Wrote $(wc -l < "$SESSION_LIST") sessions to $SESSION_LIST (skipped: $n_done done, $n_excl excluded, $n_pfx pre-flight ERROR, $n_no_t1 without T1w)"

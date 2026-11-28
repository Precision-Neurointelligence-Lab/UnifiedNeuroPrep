#!/bin/bash
# Processing report of a DWI dataset: $RUN_DIR/reports/<DATASET>_dwi_status.txt. Written by the last job of the run_all
# chain (tools/relay.sh); run it again any time (login node, it reads files and sacct only; QC_RUN=1 also reruns the QC):
#   bash tools/make_report.sh <sessions.tsv>
# The report starts with what a person still has to check, then the details: step status per row, jobs that did
# not complete, pre-flight findings, QC summary.
set -uo pipefail
CONFIG=$(readlink -f "${1:?usage: bash tools/make_report.sh <sessions.tsv>}")
PIPE=${PIPE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
. "$PIPE/lib/common.sh"
DS=$(dataset_name "$CONFIG"); Q=$RUN_DIR/qc/$DS$SC_SUFFIX; PF=$RUN_DIR/reports/${DS}_preflight.tsv
R=$RUN_DIR/reports/${DS}${SC_SUFFIX}_dwi_status.txt   # <DS>_<prefix>_status.txt in every lab pipeline (2026-11-14); mkdir -p "$(dirname "$R")"
[ "${QC_RUN:-0}" = 1 ] && ROWS= run_qc "$CONFIG" > /dev/null 2>&1
ids=$(awk -F'\t' -v c="$CONFIG" '$5 == c {print $3}' "$LOG_DIR/pipeline_jobs.tsv" 2>/dev/null | sort -u | paste -sd, -)
notdone=""
[ -n "$ids" ] && notdone=$(sacct -j "$ids" -n -X -o JobID%-16,JobName%-36,State%-14,Elapsed 2>/dev/null \
  | awk '$3 !~ /^(COMPLETED|RUNNING|PENDING|REQUEUED)/' || true)
cnt(){ [ -s "$Q/qc_flags.tsv" ] && awk -F'\t' -v s="$1" 'NR > 1 && $4 == s' "$Q/qc_flags.tsv" | wc -l || echo "?"; }
{
  echo "DWI processing report for $DS$SC_SUFFIX ($(date '+%F %T')), config $CONFIG, $(n_rows "$CONFIG") sessions"
  echo
  echo "=== TO CHECK (a person decides; write every exclusion down with reason, evidence and date)"
  echo "  QC FAIL (fix before use):            $(cnt FAIL)   -> $Q/qc_flags.tsv"
  echo "  QC INCOMPLETE (steps missing):       $(cnt INCOMPLETE)"
  echo "  QC CHECK (look at figure / report):  $(cnt CHECK)   picture review list: $Q/ai_review_list.tsv"
  echo "  not processed (no QSIPrep output):   $(cnt NOT_DONE)"
  np=$(compgen -G "$RUN_DIR/locks/$DS.pending/*.dec" | wc -l)
  [ "$np" -gt 0 ] && echo "  relay decisions still queued:        $np   -> run run_all.sh again (they submit the next steps)"
  rf=$(awk -F'\t' -v c="$CONFIG" '$2 == c {print $3}' "$LOG_DIR/qsiprep_report_failed.tsv" 2>/dev/null | sort -u | wc -l)
  [ "$rf" -gt 0 ] && echo "  QSIPrep HTML report missing:         $rf   (outputs complete, report step crashed) -> $LOG_DIR/qsiprep_report_failed.tsv"
  echo "  jobs that did not complete:          $( [ -n "$notdone" ] && echo "$notdone" | wc -l || echo 0)   (list below)"
  [ -s "$PF" ] && echo "  pre-flight ERROR / WARN:             $(awk -F'\t' '$1=="ERROR"' "$PF" | wc -l) / $(awk -F'\t' '$1=="WARN"' "$PF" | wc -l)   -> $PF"
  sk=${CONFIG%.tsv}_skipped.tsv
  [ -s "$sk" ] && [ "$(wc -l < "$sk")" -gt 1 ] && echo "  session folders left out (no DWI/T1w): $(( $(wc -l < "$sk") - 1 ))   -> $sk"
  echo "  overview pages: $Q/index.html; Box version (if staged): \$BOX_OUT/<BOX_NAME>/dwi_reports/index.html"
  echo
  echo "=== jobs that did not complete (sacct)"
  echo "    TIMEOUT / OUT_OF_MEMORY / NODE_FAIL / PREEMPTED = infrastructure: never a reason to exclude; give more time or"
  echo "    memory if needed and run run_all.sh again. FAILED = read the log first: exclude only when the data cause it."
  [ -n "$notdone" ] && echo "$notdone" | sed 's/^/    /' || echo "    none"
  echo
  echo "=== step status per row (logs: $LOG_DIR, job name and row number in the file name)"
  ROWS= bash "$PIPE/tools/status_all.sh" "$CONFIG"
  echo
  echo "=== automatic QC: $( [ -s "$Q/qc_flags.tsv" ] && echo "$Q" || echo "not run yet (bash tools/submit_qc.sh $CONFIG)")"
  [ -s "$Q/qc_flags.tsv" ] && awk -F'\t' 'NR > 1 && $4 != "OK" {printf "    row %s sub-%s ses-%s %s: %s\n", $1, $2, $3, $4, $5}' "$Q/qc_flags.tsv" | head -200
} > "$R.tmp.$$" 2>&1
mv "$R.tmp.$$" "$R"
echo "report: $R"

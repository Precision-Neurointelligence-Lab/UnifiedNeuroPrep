#!/bin/bash
# Fetch selected members of remote zips (remote_zip_members.py) through a private `rclone serve http`.
# Run it as a batch job (or several array tasks on different nodes), not on a shared login node:
#  1) a job-private `rclone serve http` on a unix socket in a mode-700 temporary directory (no network port), stopped by
#     the EXIT trap when the job ends;
#  2) a network probe (150 MB range of PROBE_ZIP, net_probe.sh); below MIN_MBPS the task exits WITHOUT resubmitting
#     and the faster tasks drain the shared claim queue (if every task is slow, stop and investigate);
#  3) the claim queue over all zips in ZIP_LIST.
# Required env: REMOTE   rclone path of the folder holding the zips (e.g. myremote:release/sessions)
#               ZIP_LIST listing of that folder: `rclone lsl REMOTE > list.txt` (saved once)
#               OUT      destination folder; KEEP regex on member paths to fetch
# Optional env: REQUIRE (regex: a zip is done only if >= 1 kept member matches), PROBE_ZIP (default: first zip),
#               MIN_MBPS (15), WORKERS (4), LIMIT (0 = all), TMPDIR (node-local disk preferred),
#               NET_PROBE_LOG (probe history TSV), LOG_DIR (default: dirname OUT)
# Slurm: pass parameters through an env file you `source`, or `--export` values WITHOUT commas (sbatch splits
# --export at commas). Slurm runs a spooled copy of the batch script, so SCRIPTS must point at this folder.
#   SCRIPTS=/path/to/skills/data-transfer/scripts sbatch --array=0-7 --time=<limit> --requeue \
#     --wrap "source params.env; bash \$SCRIPTS/zip_members_job.sh"
set -euo pipefail
: "${REMOTE:?}" "${ZIP_LIST:?}" "${OUT:?}" "${KEEP:?}"
S=${SCRIPTS:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}
MIN_MBPS=${MIN_MBPS:-15}; WORKERS=${WORKERS:-4}; LIMIT=${LIMIT:-0}
LOG_DIR=${LOG_DIR:-$(dirname "$OUT")}; mkdir -p "$LOG_DIR"
PROBE_ZIP=${PROBE_ZIP:-$(awk '$NF ~ /\.zip$/ {print $NF; exit}' "$ZIP_LIST")}
TASK=${SLURM_ARRAY_TASK_ID:-0}; TAG=${SLURM_ARRAY_JOB_ID:-${SLURM_JOB_ID:-$$}}_$TASK
RUNDIR=$(mktemp -d "${TMPDIR:-/tmp}/rcserve.XXXXXX"); chmod 700 "$RUNDIR"; SOCK=$RUNDIR/rclone.sock
rclone serve http "$REMOTE" --addr "unix://$SOCK" --read-only --dir-cache-time 72h --vfs-cache-mode off \
  --log-level NOTICE --log-file "$LOG_DIR/zip_members_serve_${TAG}.log" &
SERVE=$!
trap 'kill $SERVE 2>/dev/null || true; rm -rf "$RUNDIR"' EXIT
for i in $(seq 60); do [ -S "$SOCK" ] && break; sleep 5; done
[ -S "$SOCK" ] || { echo "rclone serve did not start; see $LOG_DIR/zip_members_serve_${TAG}.log" >&2; exit 1; }
curl -s --unix-socket "$SOCK" http://localhost/ -o /dev/null      # first listing of the folder (can take a while)
MBPS=$(bash "$S/net_probe.sh" --socket "$SOCK" "$PROBE_ZIP" 2>/dev/null || echo 0)
echo "host $(hostname -s) probe ${MBPS} MB/s (min $MIN_MBPS)"
if ! python3 -c "import sys; sys.exit(0 if float('$MBPS') >= $MIN_MBPS else 1)"; then
  echo "slow node: exiting, the other tasks take the queue"; exit 0
fi
python3 "$S/remote_zip_members.py" --socket "$SOCK" --zip-list "$ZIP_LIST" --out "$OUT" \
  --log "${OUT}_log_task${TASK}.tsv" --task-id "$TASK" --workers "$WORKERS" \
  --limit "$LIMIT" --keep "$KEEP" ${REQUIRE:+--require "$REQUIRE"}

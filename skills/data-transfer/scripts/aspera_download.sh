#!/bin/bash
# Download every path of a portal Aspera transfer spec (from aspera_spec_from_har.py) with ascp, then check progress
# and md5 sums (check_aspera_download.py). Resumable (-k 2): run it again, or chain the next job after this one.
# Run it on the host whose IP address made the token (as a batch job with an explicit time limit on a cluster).
# Env:  DEST      destination folder (required)
#       ASCP_KEY  private key for token authentication (required; ships with the Aspera CLI / SDK, e.g.
#                 <aspera install>/etc/aspera_tokenauth_id_rsa or aspera_bypass_rsa.pem; inside a container image it is
#                 a path inside the image)
#       SPEC      transfer spec JSON (default ~/.aspera_spec/ts_full.json)
#       SRC_BASE  common path prefix not to recreate under DEST
#       NSESS     parallel ascp sessions (default 2; every session sends the same full list, -C i:N splits the work)
#       RATE      target rate per session (default 1000m)
# Optional $1 = seconds limit, for a speed test with the SAME session count as the real run (a single-session test
# leaves .partial files that later confuse naive checks).
# The token accepts ONLY the exact full path list: never pass a subset ("token doesn't match file list").
# After a restart ascp first compares every listed file with the server; with ~10,000 files that can take about an
# hour with no data flowing, which is normal.
set -uo pipefail
: "${DEST:?set DEST}"; : "${ASCP_KEY:?set ASCP_KEY}"
SPEC=${SPEC:-$HOME/.aspera_spec/ts_full.json}; NS=${NSESS:-2}; SRC_BASE=${SRC_BASE:-}; RATE=${RATE:-1000m}
HERE=${SCRIPTS:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}   # set SCRIPTS under Slurm (spooled script copy)
command -v ascp >/dev/null || { echo "ascp not found (install the Aspera CLI)" >&2; exit 2; }
mkdir -p "$DEST"; umask 077
PRIV=$(dirname "$SPEC"); TAG=${SLURM_JOB_ID:-$$}
LIST=$PRIV/file_list_$TAG.txt; ENVF=$PRIV/ascp_env_$TAG.sh
python3 - "$SPEC" "$LIST" "$ENVF" <<'PY'
import json, shlex, sys
spec, lst, envf = sys.argv[1:4]
ts = json.load(open(spec))['transfer_specs'][0]['transfer_spec']
open(lst, 'w').write(''.join(p['source'] + '\n' for p in ts['paths']))
with open(envf, 'w') as f:
    for k, v in [('RHOST', ts['remote_host']), ('RUSER', ts['remote_user']),
                 ('SSHP', ts.get('ssh_port', 33001)), ('FASPP', ts.get('fasp_port', 33001))]:
        f.write('%s=%s\n' % (k, shlex.quote(str(v))))
    f.write('export ASPERA_SCP_TOKEN=%s\n' % shlex.quote(ts['token']))
    if ts.get('cookie'):
        f.write('export ASPERA_SCP_COOKIE=%s\n' % shlex.quote(ts['cookie']))
PY
source "$ENVF"; rm -f "$ENVF"
echo "$(date) host $(hostname -s) files $(wc -l < "$LIST") sessions $NS dest $DEST"
for i in $(seq 1 "$NS"); do
  L=$PRIV/ascp_${TAG}_$i.log
  CMD=(ascp -i "$ASCP_KEY" -P "$SSHP" -O "$FASPP" -l "$RATE" -k 2 -q -C "$i:$NS" --mode=recv --user="$RUSER"
       --host="$RHOST" --file-list="$LIST" "$DEST/")
  [ -n "$SRC_BASE" ] && CMD+=(--src-base="$SRC_BASE")
  if [ -n "${1:-}" ]; then timeout "$1" "${CMD[@]}" > "$L" 2>&1 & else "${CMD[@]}" > "$L" 2>&1 & fi
  sleep 5
done
rc=0; for j in $(jobs -p); do wait "$j"; r=$?; [ "$r" -ne 0 ] && rc=$r; done
echo "$(date) ascp sessions done, last nonzero rc=$rc"
for i in $(seq 1 "$NS"); do grep -h -v -i -E "token|cookie" "$PRIV/ascp_${TAG}_$i.log" | tail -3; done
python3 "$HERE/check_aspera_download.py" "$DEST" "$LIST" "$SRC_BASE"

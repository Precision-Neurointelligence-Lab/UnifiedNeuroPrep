#!/bin/bash
# Network probe for download jobs (data-transfer skill): read a byte range of a large remote file, print MB/s and
# append one row to a probe history TSV (date, job, host, MB/s, method, target), so you learn which nodes are fast.
#   net_probe.sh --socket <unix socket of `rclone serve http`> <file under the served folder> [offset] [bytes]
#   net_probe.sh --rclone <remote:path/to/large/file> [offset] [bytes]   # subtracts the per-call lookup overhead
#   net_probe.sh --url <https://host/path/to/large/file> [offset] [bytes] # server must support HTTP Range requests
# Default: 150 MB starting at 700 MB (the file must be larger than offset + bytes).
# History file: $NET_PROBE_LOG (default ./node_network_probe.tsv).
# A result above 1000 MB/s almost always means the read FAILED (0 bytes in 0 s): the script then prints 0.
set -uo pipefail
MODE=${1:?--socket|--rclone|--url}; TARGET=${2:?target}; OFF=${3:-700000000}; CNT=${4:-150000000}; SOCK=""
if [ "$MODE" = "--socket" ]; then SOCK=$TARGET; TARGET=${3:?file}; OFF=${4:-700000000}; CNT=${5:-150000000}; fi
now(){ date +%s.%N; }
o=0
case "$MODE" in
  --socket)
    a=$(now); GOT=$(curl -s --fail --unix-socket "$SOCK" -r "$OFF-$((OFF+CNT-1))" "http://localhost/$TARGET" \
                    -o /dev/null -w '%{size_download}'); b=$(now); METHOD=serve_http_curl ;;
  --url)
    a=$(now); GOT=$(curl -s --fail -L -r "$OFF-$((OFF+CNT-1))" "$TARGET" -o /dev/null -w '%{size_download}'); b=$(now)
    METHOD=https_curl ;;
  --rclone)
    a0=$(now); rclone cat --offset "$OFF" --count 1 "$TARGET" > /dev/null; o=$(python3 -c "print($(now)-$a0)")
    a=$(now); GOT=$(rclone cat --offset "$OFF" --count "$CNT" "$TARGET" | wc -c); b=$(now); METHOD=rclone_cat ;;
  *) echo "unknown mode $MODE" >&2; exit 2 ;;
esac
# compare the bytes received with the bytes requested: an error page or a refused read arrives "fast"
MBPS=$(python3 -c "got=int('${GOT:-0}' or 0); d=max($b-$a-$o,0.1); r=$CNT/1e6/d
print('0' if got < $CNT or r > 1000 else '%.1f' % r)")
P=${NET_PROBE_LOG:-./node_network_probe.tsv}
[ -f "$P" ] || echo -e "date\tjob\thost\tMB_per_s\tmethod\ttarget" > "$P"
echo -e "$(date '+%F %T')\t${SLURM_ARRAY_JOB_ID:-${SLURM_JOB_ID:-interactive}}_${SLURM_ARRAY_TASK_ID:-0}\t$(hostname -s)\t$MBPS\t$METHOD\t$TARGET" >> "$P"
echo "$MBPS"

#!/bin/sh
# Run LST-AI with the repeatable greedy wrapper first on PATH.
# Optional first arguments "--cpu-threads N" limit LST-AI's torch / numpy / ITK CPU threads to N
# (without a limit they use every core of the machine); every other argument goes to lst unchanged.
set -eu
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PATH="$script_dir:$PATH"
export PATH
if [ "${1:-}" = "--cpu-threads" ]; then
  case "${2:-}" in
    ''|*[!0-9]*|0) echo "run_lst.sh: --cpu-threads needs a positive integer" >&2; exit 2 ;;
  esac
  for name in OMP_NUM_THREADS MKL_NUM_THREADS OPENBLAS_NUM_THREADS NUMEXPR_NUM_THREADS \
              ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS; do
    eval "$name=\$2"
    export "$name"
  done
  shift 2
fi
exec lst "$@"

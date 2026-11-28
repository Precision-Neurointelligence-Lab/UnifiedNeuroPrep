#!/usr/bin/env bash
# Run the repository CLI directly with one system Python installation.
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PYTHON=${UNIFIEDNEUROPREP_PYTHON:-python3}
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
  echo "UnifiedNeuroPrep needs Python 3.11 or newer (set UNIFIEDNEUROPREP_PYTHON if needed)." >&2
  exit 2
}
export PYTHONPATH="$REPO/src${PYTHONPATH:+:$PYTHONPATH}"
export UNIFIEDNEUROPREP_HOME="$REPO"
exec "$PYTHON" -m unifiedneuroprep.cli "$@"

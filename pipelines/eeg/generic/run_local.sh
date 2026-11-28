#!/usr/bin/env bash
# Run the generic BIDS EEG workflow on a workstation.
set -euo pipefail
[ "$#" -eq 3 ] || { echo "usage: run_local.sh BIDS OUTPUT STUDY" >&2; exit 2; }
BIDS=$(cd "$1" && pwd)
mkdir -p "$2"
OUT=$(cd "$2" && pwd)
PIPE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
REPO=$(cd "$PIPE/../.." && pwd)
SCRIPT=$PIPE/generic/preprocess.py
args=(--bids "$BIDS" --output "$OUT" --event-column "${EEG_EVENT_COLUMN:-trial_type}"
      --open-labels "${EEG_OPEN_LABELS:-EO,eyes_open,eyes open}"
      --closed-labels "${EEG_CLOSED_LABELS:-EC,eyes_closed,eyes closed}"
      --montage "${EEG_MONTAGE:-}" --source-atlas "${EEG_SOURCE_ATLAS:-Schaefer2018_100Parcels_7Networks_order}"
      --line-freq "${EEG_LINE_FREQ:-}" --reference "${EEG_REFERENCE:-auto}")
[ "${EEG_ICA:-true}" = true ] || args+=(--no-ica)
[ "${EEG_SOURCE:-false}" = true ] && args+=(--source)
# Slurm array tasks: only these subjects (per-subject results); the finish job then collects the route outputs.
[ -n "${EEG_PARTICIPANTS:-}" ] && args+=(--participants "$EEG_PARTICIPANTS")
[ "${EEG_COLLECT:-false}" = true ] && args+=(--collect)
case ${EEG_RUNTIME:-docker} in
  docker)
    image=${EEG_IMAGE:-unifiedneuroprep:0.1}
    if [ "$image" = unifiedneuroprep:0.1 ] && ! docker image inspect "$image" >/dev/null 2>&1; then
      echo "Preparing the included EEG environment (first run only)..." >&2
      docker build -f "$REPO/containers/Dockerfile" -t "$image" "$REPO"
    fi
    exec docker run --rm --user "$(id -u):$(id -g)" \
      --cpus "${EEG_THREADS:-1}" --memory "${EEG_MEMORY_MB:-2048}m" \
      --env "OMP_NUM_THREADS=${EEG_THREADS:-1}" --env "OPENBLAS_NUM_THREADS=${EEG_THREADS:-1}" \
      --mount "type=bind,src=$REPO,dst=$REPO,readonly" \
      --mount "type=bind,src=$BIDS,dst=$BIDS,readonly" \
      --mount "type=bind,src=$OUT,dst=$OUT" \
      --entrypoint /opt/unifiedneuroprep-venv/bin/python \
      "$image" "$SCRIPT" "${args[@]}"
    ;;
  apptainer)
    # `singularity` takes the same syntax and stands in when `apptainer` is not installed.
    engine=$(command -v apptainer || command -v singularity || echo apptainer)
    exec "$engine" exec --cleanenv \
      --env "OMP_NUM_THREADS=${EEG_THREADS:-1}" --env "OPENBLAS_NUM_THREADS=${EEG_THREADS:-1}" \
      --bind "$REPO:$REPO:ro" --bind "$BIDS:$BIDS:ro" --bind "$OUT:$OUT" \
      "${EEG_IMAGE:?Set EEG_IMAGE to a SIF path or docker:// URI}" \
      /opt/unifiedneuroprep-venv/bin/python "$SCRIPT" "${args[@]}"
    ;;
  python)
    export OMP_NUM_THREADS="${EEG_THREADS:-1}" OPENBLAS_NUM_THREADS="${EEG_THREADS:-1}"
    exec "${EEG_PYTHON:-python3}" "$SCRIPT" "${args[@]}"
    ;;
  *) echo "unknown EEG_RUNTIME: $EEG_RUNTIME" >&2; exit 2 ;;
esac

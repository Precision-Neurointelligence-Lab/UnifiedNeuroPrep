# Activate a supplied Python environment; load any site modules before this script.
: "${PIPELINE_PYENV:?Set PIPELINE_PYENV to an existing Python environment}"
[ -x "$PIPELINE_PYENV/bin/python3" ] || { echo "missing $PIPELINE_PYENV/bin/python3" >&2; return 1; }
source "$PIPELINE_PYENV/bin/activate"
python3 -c "" || { echo "Python environment cannot start: $PIPELINE_PYENV" >&2; return 1; }
export PYTHONNOUSERSITE=1

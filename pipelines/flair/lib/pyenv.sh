# Activate the supplied Python environment without requiring a module system.
PYENV=${PYENV:-${PIPELINE_PYENV:?Set PIPELINE_PYENV to an existing Python environment}}
[ -x "$PYENV/bin/python3" ] || { echo "missing $PYENV/bin/python3" >&2; return 1; }
source "$PYENV/bin/activate"
python3 -c "" || { echo "Python environment cannot start: $PYENV" >&2; return 1; }
export PYTHONNOUSERSITE=1

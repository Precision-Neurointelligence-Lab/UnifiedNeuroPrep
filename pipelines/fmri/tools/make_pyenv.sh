#!/bin/bash
# Build (or rebuild) the shared Python environment used by steps 2-5 and the tools, so that anyone in the group can
# run the pipeline without installing anything in their own HOME. Run it inside a short job, e.g.
#   srun -p dev -n 1 -c 2 --mem 8G -t 00:30:00 bash tools/make_pyenv.sh
# Target: $PIPELINE_PYENV (default $GROUP_HOME/updated_pipelines/pyenv_fmriprep_nilearn), a venv on top of the
# An available Python 3.12 module. Wheels only (--only-binary): older host libraries may not build newer sources, and
# the pinned versions are the ones every lab dataset was processed with (ExampleStudy, ExampleStudy, ExampleStudy, ExampleStudy).
# On some managed clusters, $GROUP_HOME points to a primary group rather than this project's shared software folder.
# LAB_HOME overrides it when the project's software is in another group folder.
export GROUP_HOME="${LAB_HOME:-${GROUP_HOME:?Set LAB_HOME or GROUP_HOME}}"
set -euo pipefail
PIPELINE_PYENV="${PIPELINE_PYENV:?Set PIPELINE_PYENV}"
command -v python3 >/dev/null || { echo "Python 3 is required" >&2; exit 1; }
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-$SCRATCH/pipcache}"
export PYTHONNOUSERSITE=1          # never pick up packages from the builder's ~/.local
if [ ! -x "$PIPELINE_PYENV/bin/python3" ]; then
  python3 -m venv "$PIPELINE_PYENV"
fi
"$PIPELINE_PYENV/bin/python3" -m pip install --upgrade pip
# hdf5storage 0.2.2 (NumPy 2 compatible; 0.1.19 crashed on np.unicode_) writes MATLAB v7.3, mat73 reads it
# (both since 2026-10-31). setuptools kept for older tools that still import distutils.
"$PIPELINE_PYENV/bin/python3" -m pip install --only-binary=:all: "setuptools>=70" \
  "numpy==2.2.6" "scipy==1.15.3" "pandas==2.2.3" "nilearn==0.13.1" "nibabel==5.4.2" "scikit-learn==1.7.2" \
  "joblib==1.6.0" "h5py>=3.10" "hdf5storage==0.2.2" "mat73==0.65"
# matplotlib 3.10.9 (QC pictures; added 2026-11-01 without changing any other package version)
"$PIPELINE_PYENV/bin/python3" -m pip install --only-binary=:all: "matplotlib==3.10.9"
# openpyxl 3.1.5 + et_xmlfile 2.0.0 (read delivered .xlsx phenotype tables; added 2026-11-02 with --no-deps, no other
# package changed)
"$PIPELINE_PYENV/bin/python3" -m pip install --no-deps --only-binary=:all: "et_xmlfile==2.0.0" "openpyxl==3.1.5"
# A build interrupted half-way leaves a package that pip reports as installed but that does not import (seen with
# pandas, 2026-10-28): check every import and force-reinstall what fails.
for spec in "numpy==2.2.6" "scipy==1.15.3" "pandas==2.2.3" "nilearn==0.13.1" "nibabel==5.4.2" "scikit-learn==1.7.2" \
            "joblib==1.6.0" "h5py>=3.10" "hdf5storage==0.2.2" "mat73==0.65"; do
  mod="${spec%%[=>]*}"; [ "$mod" = scikit-learn ] && mod=sklearn
  if ! "$PIPELINE_PYENV/bin/python3" -c "import $mod" 2>/dev/null; then
    echo "import $mod failed: reinstalling $spec"
    "$PIPELINE_PYENV/bin/python3" -m pip install --force-reinstall --no-deps --only-binary=:all: "$spec"
  fi
done
"$PIPELINE_PYENV/bin/python3" - <<'PY'
import nilearn, nibabel, pandas, scipy, numpy, sklearn, h5py, hdf5storage, mat73, matplotlib, openpyxl, sys
print("python", sys.version.split()[0])
for m in (numpy, scipy, pandas, nilearn, nibabel, sklearn, h5py, hdf5storage, matplotlib, openpyxl):
    print(f"  {m.__name__:12s} {m.__version__}")
PY
# group members read and execute, nobody but the owner writes
chmod -R g+rX,o-rwx "$PIPELINE_PYENV"
echo "environment ready: $PIPELINE_PYENV"

#!/bin/bash
# Study settings shared by every step. Sourced by the submit scripts; any variable can also be
# overridden from the environment, e.g.  DATA_ROOT=$SCRATCH/MyStudy BIDS_DIR=/path/to/bids bash submit_fmriprep.sh
# Same variables as $GROUP_HOME/fmriprep_nilearn_HPC_pipeline/config.sh, plus the per-session folders.

# On some managed clusters, $GROUP_HOME points to a primary group rather than this project's shared software folder.
# LAB_HOME overrides it when the project's software is in another group folder.
export GROUP_HOME="${LAB_HOME:-${GROUP_HOME:?Set LAB_HOME or GROUP_HOME}}"

# again without normal when the job also lists another partition (2026-11-13; shell and Python callers alike)
_PL_CODE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# A job submitted from a shell with the pipeline venv active but the python module not loaded (pyenv.sh before
# 2026-11-27 skipped a failed module load silently) inherits the venv PATH without libpython: python3 then fails with "libpython3.12.so.1.0: cannot open shared object file",
# exit 127, and bigmem packs passed that PATH on to every relay (2026-11-27, example study packs failing every session in
# 1 min). Drop a venv whose python3 does not start; steps that need it source pyenv.sh, which loads the module first.
if [ -n "${VIRTUAL_ENV:-}" ] && ! "$VIRTUAL_ENV/bin/python3" -c "" >/dev/null 2>&1; then
  PATH=$(printf "%s" "$PATH" | tr ":" "\n" | grep -vxF "$VIRTUAL_ENV/bin" | paste -sd: -); export PATH; unset VIRTUAL_ENV
fi
for _d in $(printf "%s" "$PATH" | tr ":" "\n" | grep "/pyenv_[^/]*/bin$" || true); do
  "$_d/python3" -c "" >/dev/null 2>&1 || { PATH=$(printf "%s" "$PATH" | tr ":" "\n" | grep -vxF "$_d" | paste -sd: -); export PATH; }
done; unset _d
# the shared scheduling functions of every lab pipeline (common/sched.sh, common/README.md rule 16)
[ -f "$_PL_CODE_ROOT/common/sched.sh" ] && . "$_PL_CODE_ROOT/common/sched.sh"

: "${DATA_ROOT:?Set DATA_ROOT (study root on \$SCRATCH, e.g. DATA_ROOT=\$SCRATCH/MyStudy)}"
BIDS_DIR="${BIDS_DIR:-$DATA_ROOT/BIDS}"
FMRIPREP_DIR="${FMRIPREP_DIR:-$DATA_ROOT/fmriprep}"          # merged per-session outputs (what step 2 reads)
FMRIPREP_WORK="${FMRIPREP_WORK:-$DATA_ROOT/fmriprep_work}"    # per-session work dirs (<tag>/)
ROI_DIR="${ROI_DIR:-$DATA_ROOT/ROISignals}"
LOG_DIR="${LOG_DIR:-$DATA_ROOT/logs}"
# Subject / session lists and batch files written by the submit scripts (kept out of the code folder).
LIST_DIR="${LIST_DIR:-$DATA_ROOT/subject_lists}"

# Per-session layout (one fMRIPrep run per subject x session, see README):
SES_OUT_DIR="${SES_OUT_DIR:-$DATA_ROOT/fmriprep_ses}"        # running fMRIPrep output of one session (<tag>/), removed after step 1
TAR_DIR="${TAR_DIR:-$DATA_ROOT/fmriprep_ses_tars}"           # <tag>.tar.gz = whole fMRIPrep output of the session
FS_MIN_DIR="${FS_MIN_DIR:-$DATA_ROOT/freesurfer_min}"        # <tag>/stats + key FreeSurfer volumes
FILTER_DIR="${FILTER_DIR:-$DATA_ROOT/filters}"               # <tag>.json BIDS filter; filters_override/<tag>.json wins
T1_DIR="${T1_DIR:-$DATA_ROOT/brain_nii}"                     # <tag>_desc-brain_T1w.nii.gz (FreeSurfer brain.mgz)
FS_TABLE_DIR="${FS_TABLE_DIR:-$DATA_ROOT/fs_tables}"         # fs_<atlas>.csv + <DS>_freesurfer_stats.csv
# Step 2 only reads sessions whose fmriprep/sub-X_ses-Y.html marker exists (written last by post_session.sh).
export REQUIRE_SESSION_MARKER="${REQUIRE_SESSION_MARKER:-1}"

ATLAS_DIR="${ATLAS_DIR:-$_PL_CODE_ROOT/../../assets/Parcellation}"
# TemplateFlow files used by step 7 (space conversion): template-to-template transform and the 2 mm MNI152NLin6Asym grid.
TEMPLATEFLOW_DIR="${TEMPLATEFLOW_DIR:-$_PL_CODE_ROOT/../../assets/templateflow}"
# Default 25.1.3 (sMRIPrep 0.18.0 + FreeSurfer 7.3.2-20220804): the version ExampleStudy, ExampleStudy, ExampleStudy and ExampleStudy were processed
# with (user decision 2026-10-28, so all our datasets share one anatomy / brain-mask version). Keep one version within a
# dataset. The lab's group pipeline uses 25.2.7 (sMRIPrep 0.19.5, same FreeSurfer build); set
# FMRIPREP_IMG=$GROUP_HOME/fmriprep-25.2.7.simg to use it. Note: fMRIPrep >= 25.2 passes the subject's session list to
# sdcflows itself, so the per-session filter must not carry "session" under "fmap" (the array and retry scripts drop it
# for >= 25.2; with 25.2.7 and the old filter every task died at workflow build: "Filters include session, but session
# is already defined", ExampleStudy 2026-10-28).
FMRIPREP_IMG="${FMRIPREP_IMG:-$GROUP_HOME/fmriprep-25.1.3.simg}"
FS_LICENSE="${FS_LICENSE:-$GROUP_HOME/FreesurferLicense/freesurfer.txt}"
# sdcflows field map mask fix (2026-11-14, docs/LESSONS.md lesson 33): fMRIPrep 25.1.3 tasks (array, pack, retry)
# get the patched sdcflows/utils/tools.py, which replaces a degenerate field map brain mask (1-2 voxels or the whole
# image) that made the boldref -> field map registration fail. Bound through APPTAINER_BIND so that tasks queued before
# the change get it too. SDC_MASK_PATCH=0 switches it off. sdc_fallback = the second attempt of the SDC fallback below.
case "${SLURM_JOB_NAME:-}" in
  fmriprep|fmriprep_pack|retry_run|sdc_fallback)
    _SDC_PATCH="$_PL_CODE_ROOT/01_fmriprep/patches/sdcflows_2.13.1_utils_tools.py"
    if [ "${SDC_MASK_PATCH:-1}" != "0" ] && [ -f "$_SDC_PATCH" ] && [[ "$(basename "$FMRIPREP_IMG")" == *25.1.3* ]] \
       && [[ ",${APPTAINER_BIND:-}," != *",$_SDC_PATCH:"* ]]; then
      export APPTAINER_BIND="${APPTAINER_BIND:+$APPTAINER_BIND,}$_SDC_PATCH:/opt/conda/envs/fmriprep/lib/python3.12/site-packages/sdcflows/utils/tools.py"
    fi
    # mris_expand thread fix (2026-11-26, lesson 101): sMRIPrep 0.18.0 gives mris_expand OMP_NUM_THREADS = 1.5 x the
    # threads nipype booked, so lh + rh ran 2 x 6 threads in 8 cores (scheduler oversubscription warning). The patched
    # interface uses exactly the booked threads (25.1.3: sMRIPrep 0.18.0; 25.2.7: 0.19.5, other site-packages path).
    # Same binding route as above; THREAD_PATCH=0 switches it off.
    _THR_PATCH=""
    case "$(basename "$FMRIPREP_IMG")" in
      *25.1.3*) _THR_PATCH="$_PL_CODE_ROOT/01_fmriprep/patches/smriprep_0.18.0_interfaces_freesurfer.py"
                _THR_DEST=/opt/conda/envs/fmriprep/lib/python3.12/site-packages/smriprep/interfaces/freesurfer.py ;;
      *25.2.7*) _THR_PATCH="$_PL_CODE_ROOT/01_fmriprep/patches/smriprep_0.19.5_interfaces_freesurfer.py"
                _THR_DEST=/app/.pixi/envs/fmriprep/lib/python3.12/site-packages/smriprep/interfaces/freesurfer.py ;;
    esac
    if [ "${THREAD_PATCH:-1}" != "0" ] && [ -n "$_THR_PATCH" ] && [ -f "$_THR_PATCH" ] \
       && [[ ",${APPTAINER_BIND:-}," != *",$_THR_PATCH:"* ]]; then
      export APPTAINER_BIND="${APPTAINER_BIND:+$APPTAINER_BIND,}$_THR_PATCH:$_THR_DEST"
    fi ;;
esac

# SDC fallback (2026-11-16, 01_fmriprep/sdc_fallback.py, docs/LESSONS.md Reruns row 15): every finished session
# is scored (SDC edge score of each run); the post stage of run_all judges every run against the whole dataset, and a
# session with a clearly wrong distortion correction gets ONE automatic second attempt (FreeSurfer reused): with the
# other field map when another one is IntendedFor the run, else with the same field maps and a new random seed. The
# better attempt is kept and recorded (known_issues_manual.tsv); --ignore fieldmaps is never automatic.
#   1      score + judge + rerun (default)
#   score  score + judge + record only; nothing is rerun
#   0      off
export SDC_FALLBACK="${SDC_FALLBACK:-1}"

# normal + preemptible (2026-11-13): Slurm starts a task where room comes first; normal is not preempted (512 cores per
PARTITION="${PARTITION:-normal}"
ACCOUNT="${ACCOUNT:-}"

# Sessions a person decided to process without FreeSurfer (FreeSurfer fails or hangs on their T1w, e.g. large lesions):
# $DATA_ROOT/no_freesurfer_sessions.tsv, one "<sub> <ses> <reason>" per line (sub-/ses- prefixes accepted); written by
# tools/no_freesurfer.sh. no_fs_session <sub> <ses> -> exit 0 when listed.
NO_FS_LIST="${NO_FS_LIST:-$DATA_ROOT/no_freesurfer_sessions.tsv}"
no_fs_session() { [ -s "$NO_FS_LIST" ] && awk -v s="${1#sub-}" -v e="${2#ses-}" '{a=$1; b=$2; sub(/^sub-/,"",a); sub(/^ses-/,"",b); if (a==s && b==e) f=1} END{exit !f}' "$NO_FS_LIST"; }

# Plain-language processing log of the dataset (common/README.md rule 12): $DATA_ROOT/<DS>_processing_log.md, one entry
# per stage (time, step, counts) plus the notes of each step the first time it appears (common/step_notes.txt).
#   steplog --step <key of step_notes.txt> [--event submitted|done|stopped|...] [--detail "text"]...
# Never fails the caller; nothing is written with DRY_RUN=1. STEP_LOG=<file> writes elsewhere.
PL_CODE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
steplog() {
  [ "${DRY_RUN:-0}" = "1" ] && return 0
  [ -f "$PL_CODE_ROOT/common/step_log.py" ] || return 0
  local ds="${DS:-$(basename "$DATA_ROOT")}"
  python3 "$PL_CODE_ROOT/common/step_log.py" log --pipeline fmri --log "${STEP_LOG:-$DATA_ROOT/${ds}_processing_log.md}" \
    --dataset "$ds" "$@" > /dev/null || true
}

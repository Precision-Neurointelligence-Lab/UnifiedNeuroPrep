# Shared settings and helpers of the FLAIR / WMH pipeline. Sourced by every submit and job script:
#   . "$PIPE/lib/common.sh"
# Every step works on a sessions config (<DATA_ROOT>/config/<DATASET>_sessions.tsv, tools/make_config.py), one row per
# session with one T1w and one FLAIR:
#   sub  ses  t1  flair  fs_dir  base
# t1 / flair are the raw BIDS images (read only); fs_dir is an existing complete FreeSurfer subject folder to reuse
# (empty: recon-all is run by this pipeline); base receives every output of the session:
#   <base>/lst_ai/          LST-AI probability map + binary WMH mask (native FLAIR grid)
#   <base>/freesurfer/<tag> FreeSurfer subject folder (or a link to fs_dir)
#   <base>/registrations/   FLAIR <-> T1 <-> MNI transforms and atlas labels in native FLAIR space
#   <base>/regional_stats/  per-session WMH tables
#   <base>/qc/              per-session QC metrics (qc_metrics.json) and pictures
# Slurm array index = config row (1-based, header excluded).
# Method: the lab's WMH pipeline (fvlin lab, Meishan, release 2026-10-26, copy in original/), unchanged in what it
# measures; only the orchestration (inputs from BIDS, one job per session, retries, QC tables, Box) is this pipeline's.

# On some managed clusters, $GROUP_HOME points to a primary group rather than this project's shared software folder.
# LAB_HOME overrides it when the project's software is in another group folder.
export GROUP_HOME="${LAB_HOME:-${GROUP_HOME:?Set LAB_HOME or GROUP_HOME}}"
PIPE=${PIPE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
# again without normal when the job also lists another partition (2026-11-13; shell and Python callers alike)
FMRI_PIPE=${FMRI_PIPELINE:-${FMRI_PIPE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../fmri" && pwd)}}
# the shared scheduling functions of every lab pipeline (common/sched.sh, common/README.md rule 16)
. "$PIPE/common/sched.sh"
# Threads for the programs of one job: one fewer than the CPUs Slurm gave the job (SRCC notice 2026-11-04, see the
# DWI pipeline's lib/common.sh). The session job runs recon-all and LST-AI at the same time and splits them.
job_threads(){ local c=${SLURM_CPUS_PER_TASK:-1}; if [ "$c" -gt 1 ]; then echo $(( c - 1 )); else echo 1; fi; }

# ---- software (site modules + the LST-AI image) ----
# LST-AI v1.2.0 = the original pipeline's image (copied 2026-11-10). Home: updated_pipelines/containers/; the first
# copy at $GROUP_HOME/lst_ai.sif is used until it has been moved there.
if [ -z "${LSTAI_SIF:-}" ]; then
  LSTAI_SIF=${LSTAI_SIF:?Set LSTAI_SIF to the LST-AI image}
  [ -s "$LSTAI_SIF" ] || LSTAI_SIF=$GROUP_HOME/lst_ai.sif
fi
FS_LICENSE=${FS_LICENSE:-$GROUP_HOME/FreesurferLicense/freesurfer.txt}
FREESURFER_PREREQ_MODULES=${FREESURFER_PREREQ_MODULES:-biology}
FREESURFER_MODULE=${FREESURFER_MODULE:-freesurfer/7.3.2}   # the FreeSurfer of the lab's fMRI (fMRIPrep) and DWI pipelines
FSL_PREREQ_MODULES=${FSL_PREREQ_MODULES:-contribs poldrack}
FSL_MODULE=${FSL_MODULE:-fsl/6.0.6.2}                       # the version of the original WMH pipeline
PYENV=${PIPELINE_PYENV:?Set PIPELINE_PYENV to a Python environment}   # shared lab venv (pandas, matplotlib, nibabel)

# ---- method settings (identical to the original config/pipeline.cfg) ----
LESION_THRESHOLD=${LESION_THRESHOLD:-0.5}                   # LST-AI lesion probability threshold
LSTAI_REGISTRATION_THREADS=${LSTAI_REGISTRATION_THREADS:-1} # greedy registration threads inside LST-AI (reproducible)
PV_THRESHOLD_MM=${PV_THRESHOLD_MM:-10}                      # periventricular zone: within this distance of the ventricles
MNI_LOBAR_ATLAS=${MNI_LOBAR_ATLAS:-}                        # empty: $FSLDIR/data/atlases/MNI/MNI-maxprob-thr0-1mm.nii.gz
MNI_LOBAR_FILL_MM=${MNI_LOBAR_FILL_MM:-20}                  # ventricle gaps of the MNI atlas filled with the nearest lobe
JHU_LABELS_ATLAS=${JHU_LABELS_ATLAS:-}                      # empty: from $FSLDIR
JHU_TRACTS_ATLAS=${JHU_TRACTS_ATLAS:-}
BIANCA_EXCLUDED_WARN_PERCENT=${BIANCA_EXCLUDED_WARN_PERCENT:-10}   # QC review trigger, not an exclusion rule

# ---- where things go: everything a run writes outside the session bases goes to the user's own RUN_DIR ----
RUN_DIR=${RUN_DIR:-$SCRATCH/flair_wmh_HPC_pipeline}
LOG_DIR=${LOG_DIR:-$RUN_DIR/logs}
HDBET_WEIGHTS_DIR=${HDBET_WEIGHTS_DIR:-$RUN_DIR/hd_bet_params}   # HD-BET model cache of LST-AI (filled on first use)
SHA_CACHE_DIR=${SHA_CACHE_DIR:-$RUN_DIR/cache}

load_fsl(){ command -v fslhd >/dev/null || { echo "FSL is required on PATH" >&2; return 1; }; }
load_freesurfer(){ command -v recon-all >/dev/null || { echo "FreeSurfer is required on PATH" >&2; return 1; };
  export FS_LICENSE; }
# pyenv: the shared venv in this shell (module and activate are not nounset-safe: set -u is restored afterwards)
pyenv(){ local o=$-; set +u; . "$PIPE/lib/pyenv.sh"; [[ $o == *u* ]] && set -u; return 0; }

n_rows(){ awk 'NR > 1 && NF' "$1" | wc -l; }
dataset_name(){ basename "$1" | sed -E 's/_sessions\.tsv$//; s/\.tsv$//'; }
config_lines(){ awk 'NR > 1 && NF' "$1"; }
row_lock_dir(){ echo "$RUN_DIR/locks/rows_$(dataset_name "$CONFIG")/$1"; }
# read_row <config> <row>  ->  SUB SES T1 FLAIR FS_SRC BASE TAG
read_row(){
  local line
  line=$(awk -v r="$2" 'NR > 1 && NF {n++; if (n == r) {print; exit}}' "$1")
  [ -n "$line" ] || { echo "row $2 not found in $1" >&2; return 1; }
  set_row "$line"
}
set_row(){ IFS=$'\t' read -r SUB SES T1 FLAIR FS_SRC BASE <<< "$1"; FS_SRC=${FS_SRC#-}; TAG=sub-${SUB}_ses-${SES}; }

# ---- "is this session finished": every per-session table + the QC of the session ----
wmh_done(){
  local b=${1:-$BASE}
  [ -s "$b/regional_stats/wmh_summary.csv" ] && [ -s "$b/regional_stats/wmh_bullseye_stats.csv" ] &&
  [ -s "$b/regional_stats/wmh_jhu_stats.csv" ] && [ -s "$b/regional_stats/wmh_mni_lobar_stats.csv" ] &&
  [ -s "$b/registrations/step3_method.txt" ] && grep -q '"qc_complete": "PASS"' "$b/qc/qc_metrics.json" 2>/dev/null &&
  # LST-AI with the deterministic registration (01_wmh/bin/greedy, 2026-11-10): older outputs count as not done
  grep -qx "greedy_affine_jitter=0" "$b/lst_ai/lst_ai_method.txt" 2>/dev/null &&
  # statistics and QC made after that LST-AI (a session being recomputed still has the previous ones)
  [ ! "$b/registrations/step3_method.txt" -ot "$b/lst_ai/lst_ai_method.txt" ] &&
  [ ! "$b/qc/qc_metrics.json" -ot "$b/registrations/step3_method.txt" ]
}

# jobs of this dataset still queued or running: the job names of this pipeline, matched exactly (a suffix match on
# _<DATASET> let dataset "final" see the jobs of "earlier run"; 2026-11-14, as in the EEG and DWI pipelines)
dataset_jobs(){
  local ds; ds=$(dataset_name "$CONFIG")
  sched_dataset_jobs "wmh_$ds" "wmh_pack_$ds" "wmh_finish_$ds"
}
status_file(){ sched_status_file "$RUN_DIR/reports" "$(dataset_name "$CONFIG")" flair; }   # reports/<DS>_flair_status.txt

# processing log (common/README.md rule 12): $RUN_DIR/reports/<DATASET>_processing_log.md, one entry per stage (time,
# step, counts) and, the first time a step appears, its notes from common/step_notes.txt. Never fails the caller;
# nothing is written with DRY_RUN=1.   steplog <config> --step <key> [--event ...] [--detail "text"]...
steplog(){
  local cfg=$1 ds; shift
  [ "${DRY_RUN:-0}" = 1 ] && return 0
  ds=$(dataset_name "$cfg")
  python3 "$PIPE/common/step_log.py" log --pipeline flair --log "$RUN_DIR/reports/${ds}_processing_log.md" --dataset "$ds" \
    "$@" > /dev/null || true
}
in_rows(){ [ -z "${ROWS:-}" ] || [[ ",$ROWS," == *",$1,"* ]]; }   # ROWS=1,3 limits a submission to those rows
# ROWS may also name a file of row numbers (common/row_lists.py rows; the same as the DWI pipeline, 2026-11-11: before,
# ROWS=<file> reached tools/check_raw_flair.py as text and stopped run_all.sh). normalize_rows turns it into the comma
# list every step uses and stops on anything else, so a wrong ROWS never selects nothing or everything by mistake.
normalize_rows(){
  [ -n "${ROWS:-}" ] || return 0
  if [ -f "$ROWS" ]; then
    local f=$ROWS
    ROWS=$(python3 "$PIPE/common/row_lists.py" rows "$f") || { echo "ROWS=$f: no row list could be read (see above)" >&2; return 1; }
    echo "ROWS from $f: $(tr ',' '\n' <<< "$ROWS" | wc -l) rows" >&2
  fi
  ROWS=${ROWS// /}
  [[ "$ROWS" =~ ^[0-9]+(,[0-9]+)*$ ]] || { echo "ROWS must be config rows like 1,3,7 or a file of row numbers (got '$ROWS')" >&2; return 1; }
  export ROWS
}
normalize_rows || exit 1
# Excluded sessions (2026-11-11, as the DWI pipeline): rows listed in the config's exclusion file get no new job from any
# step (run_all.sh, the retries and next batches of the finish job, submit_wmh.sh). Default file: <config without
# .tsv>_excluded.tsv next to the config (config/ExampleStudy_sessions.tsv -> config/ExampleStudy_sessions_excluded.tsv);
# EXCLUDED_SESSIONS=<file> overrides, EXCLUDED_SESSIONS=none turns it off. Format: common/row_lists.py. Outputs that
# already exist stay in the tables, the QC and the Box version (processed data are never left out).
excluded_file(){ case "${EXCLUDED_SESSIONS:-}" in none) ;; "") echo "${1%.tsv}_excluded.tsv" ;; *) echo "$EXCLUDED_SESSIONS" ;; esac; }
# load_excluded <config>: the exclusion file into _EXCL (comma list, empty: none) once per process; status 1 on a
# malformed file. excluded_rows <config> prints the list.
load_excluded(){
  [ "${_EXCL_FOR:-}" = "$1" ] && return 0
  local f; f=$(excluded_file "$1"); _EXCL=""
  if [ -n "$f" ] && [ -s "$f" ]; then
    _EXCL=$(python3 "$PIPE/common/row_lists.py" excluded "$1" "$f") || { echo "exclusion file $f could not be read (see above)" >&2; return 1; }
  fi
  _EXCL_FOR=$1
}
excluded_rows(){ load_excluded "$1" && echo "$_EXCL"; }
# row_excluded <row>: is this row of $CONFIG excluded? Stops the script on a malformed exclusion file (submitting
# rows that a person held back is worse than submitting nothing).
row_excluded(){
  load_excluded "$CONFIG" || { echo "stopping: fix the exclusion file first" >&2; exit 1; }
  [[ ",$_EXCL," == *",$1,"* ]]
}
# drop_excluded <comma list>: the list without the excluded rows of $CONFIG
drop_excluded(){ load_excluded "$CONFIG" || return 1; tr ',' '\n' <<< "$1" | awk -v e=",$_EXCL," 'NF && !index(e, "," $1 ",")' | paste -sd, -; }
queued_rows(){ { squeue --me -h -r -n "$1" -o "%K" 2>/dev/null | grep -E '^[0-9]+$' | sort -u; } || true; }
# submit_array <sbatch file> <job name> <row...>   (as the DWI pipeline's submit_array)
#   env: STATUS_ONLY=1, MAX_CONCURRENT (default 400), DEPENDENCY, PARTITION / CPUS / MEM / TIME_LIMIT,
#        CONSTRAINT (Slurm -C), RIGHTSIZE=0 (keep the requests)
# Prints "array <jobid>" as its last line when something was submitted.
submit_array(){
  local sb=$1 name=$2; shift 2
  local q todo=() r
  q=" $(queued_rows "$name" | tr '\n' ' ') "
  if [ -n "${CONFIG:-}" ]; then   # rows of the exclusion file never get a job, whoever calls (submit_wmh.sh says so)
    local keep=(); for r in "$@"; do row_excluded "$r" || keep+=("$r"); done; set -- ${keep[@]+"${keep[@]}"}
  fi
  for r in "$@"; do
    if [[ "$q" == *" $r "* ]]; then echo "  row $r: already queued or running as $name, not resubmitted"; else todo+=("$r"); fi
  done
  [ ${#todo[@]} = 0 ] && { echo "nothing to submit"; return 0; }
  [ "${STATUS_ONLY:-0}" = 1 ] && { echo "STATUS_ONLY=1: would submit rows ${todo[*]}"; return 0; }
  local opts=(--parsable --job-name="$name" --array="$(IFS=,; echo "${todo[*]}")%${MAX_CONCURRENT:-400}"
              --output="$LOG_DIR/${name}_%A_%a.out" --error="$LOG_DIR/${name}_%A_%a.err"
              --export=ALL,CONFIG="$CONFIG",PIPE="$PIPE")
  [ -n "${DEPENDENCY:-}" ] && opts+=(--dependency="$DEPENDENCY")
  [ -n "${PARTITION:-}" ] && opts+=(--partition="$PARTITION")
  [ -n "${CPUS:-}" ] && opts+=(--cpus-per-task="$CPUS")
  [ -n "${MEM:-}" ] && opts+=(--mem="$MEM")
  [ -n "${TIME_LIMIT:-}" ] && opts+=(--time="$TIME_LIMIT")
  [ -n "${CONSTRAINT:-}" ] && opts+=(--constraint="$CONSTRAINT")
  mkdir -p "$LOG_DIR"
  local jid; jid=$(sbatch "${opts[@]}" "$sb")
  echo "submitted $name rows ${todo[*]} as job $jid"
  # right-size the pending tasks once enough have completed (tools/rightsize_array.py, identical in every pipeline):
  # only lowers, and only rows whose raw T1w + FLAIR are not larger than a finished one (tools/session_sizes.py)
  if [ "${RIGHTSIZE:-1}" = 1 ] && [ ${#todo[@]} -gt 10 ] && [ -z "${DEPENDENCY:-}" ]; then
    local prev; prev=$( { [ -s "$LOG_DIR/pipeline_jobs.tsv" ] && awk -F'\t' -v n="$name" '$2==n{print $3}' "$LOG_DIR/pipeline_jobs.tsv" | paste -sd, -; } || true)
    { python3 "$PIPE/tools/session_sizes.py" --config "$CONFIG" --array "$jid" --rows "$(IFS=,; echo "${todo[*]}")" >> "$LOG_DIR/task_sizes.tsv" &&
      python3 "$PIPE/tools/rightsize_array.py" watch --array "$jid" --measure "$prev" \
        --first-tasks "$(IFS=,; echo "${todo[*]}")" --sizes "$LOG_DIR/task_sizes.tsv" --log "$LOG_DIR/rightsize_log.tsv" \
        --logdir "$LOG_DIR"; } || echo "  rightsize: not set up (the array keeps its requests)"
  fi
  echo -e "$(date '+%F %T')\t$name\t$jid\trows ${todo[*]}\t$CONFIG" >> "$LOG_DIR/pipeline_jobs.tsv"
  echo "array $jid"
}

# submit_finish <dependency ids a:b:c or empty>: the finish job of a round (02_finish/finish.sbatch), with the round's
# settings (ROUND, PILOT, ROWS, AUTO_BATCH, ROWS_FILE, JOB_CAP) passed on
submit_finish(){
  local ds fj; ds=$(dataset_name "$CONFIG")
  fj=$(sbatch --parsable --job-name="wmh_finish_$ds" ${1:+--dependency=afterany:$1} -p "${PARTITION:-normal}" --requeue \
    -t 04:00:00 -c 2 --mem 16G -o "$LOG_DIR/wmh_finish_${ds}_%j.out" \
    --export=ALL,CONFIG="$CONFIG",PIPE="$PIPE",ROUND="${ROUND:-0}",PILOT="${PILOT:-0}",ROWS="${ROWS:-}",AUTO_BATCH="${AUTO_BATCH:-0}",ROWS_FILE="${ROWS_FILE:-}",SUBMITTED_FILE="${SUBMITTED_FILE:-}",JOB_CAP="${JOB_CAP:-100}" \
    "$PIPE/02_finish/finish.sbatch")
  echo -e "$(date '+%F %T')\twmh_finish_$ds\t$fj\tround ${ROUND:-0}\t$CONFIG" >> "$LOG_DIR/pipeline_jobs.tsv"
  echo "finish job $fj (after ${1:-nothing})"
}

# --constraint off the lab's slow node classes (common/sched.sh sched_node_constraint, the same in every pipeline;
# empty when AVOID_SLOW_NODES=0). Never --exclude.
node_constraint(){ sched_node_constraint; }

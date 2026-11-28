# Shared settings and helpers for every step. Sourced by the submit scripts and the sbatch scripts:
#   . "$PIPE/lib/common.sh"
# Every step works on a sessions config (config/<DATASET>_sessions.tsv), one row per scan:
#   sub  ses  bids_dir  base_dir
# bids_dir is the raw BIDS folder (QSIPrep reads only the row's session, --session-id, so it may hold all sessions);
# base_dir receives all outputs of that scan and must differ per session (check_one_session_per_base):
#   <base>/qsiprep, <base>/work_qsiprep/sub-<id>                         step 01
#   <base>/<FS_DIRNAME>/sub-<id>                                          step 02
#   <base>/qsirecon_out/<name>, <base>/work_qsirecon/<name>/sub-<id>      step 03 (<name> per recon spec)
# Paths in the config may use $SCRATCH, $GROUP_HOME, $HOME or $OAK.
# Slurm array index = config row (1-based, header excluded), the same in every step, so later steps can wait for
# earlier ones with --dependency=aftercorr:<jobid>.

# On some managed clusters, $GROUP_HOME points to a primary group rather than this project's shared software folder.
# LAB_HOME overrides it when the project's software is in another group folder.
export GROUP_HOME="${LAB_HOME:-${GROUP_HOME:?Set LAB_HOME or GROUP_HOME}}"
PIPE=${PIPE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
# again without normal when the job also lists another partition (2026-11-13; shell and Python callers alike)
# the shared scheduling functions of every lab pipeline (common/sched.sh, common/README.md rule 16)
. "$PIPE/common/sched.sh"
# Threads for the programs of one job: one fewer than the CPUs Slurm gave the job. A program started with N threads
# runs N workers plus its own main thread, and the workflow engine and the container's FUSE helpers need CPU too, so
# N = CPUs overloads the allocation. A site scheduler may flag such jobs or stop their submission
# (SRCC notice 2026-11-04: dwi2fod with 16 workers + main thread in a 16-CPU job).
job_threads(){ local c=${SLURM_CPUS_PER_TASK:-1}; if [ "$c" -gt 1 ]; then echo $(( c - 1 )); else echo 1; fi; }
QSIPREP_IMG=${QSIPREP_IMG:-$GROUP_HOME/qsiprep-1.1.1.sif}
QSIRECON_IMG=${QSIRECON_IMG:-$GROUP_HOME/qsirecon-1.2.0.sif}
FS_LICENSE_FILE=${FS_LICENSE_FILE:-$GROUP_HOME/FreesurferLicense/freesurfer.txt}
FS_MODULE=${FS_MODULE:-freesurfer/7.3.2}          # same FreeSurfer version as the fMRI pipeline (fMRIPrep 25.2.7, also in 25.1.3)
FS_DIRNAME=${FS_DIRNAME:-freesurfer_fs732}
DSI_OUT_NAME=${DSI_OUT_NAME:-dsi_studio_gqi}
# Five-tissue image for MRtrix ACT: hsvs = from FreeSurfer (step 02), fsl = from FSL FAST + FIRST (no FreeSurfer needed).
# "fast" is accepted for fsl (QSIRecon's name for it). The two variants keep separate outputs.
FIVETT=${FIVETT:-hsvs}; [ "$FIVETT" = fast ] && FIVETT=fsl
case "$FIVETT" in hsvs|fsl) ;; *) echo "FIVETT must be hsvs or fsl (got $FIVETT)" >&2; return 1 2>/dev/null || exit 1 ;; esac
if [ "$FIVETT" = fsl ]; then MR_OUT_NAME=${MR_OUT_NAME:-ss3t_fsl}; SC_SUFFIX=_fsl; else MR_OUT_NAME=${MR_OUT_NAME:-ss3t_hsvs_fs732}; SC_SUFFIX=; fi
# step 04/05 outputs: <ATLAS_SC_BASE>/<DATASET><SC_SUFFIX> (ATLAS_SC_BASE below; ATLAS_SC_ROOT overrides the whole path)
# Everything a run writes outside the base_dir goes to the user's own RUN_DIR; the code folder is read-only for the group.
RUN_DIR=${RUN_DIR:-$SCRATCH/qsiprep_qsirecon_HPC_pipeline}
LOG_DIR=${LOG_DIR:-$RUN_DIR/logs}                 # each user's own logs
SCANLIST_DIR=${SCANLIST_DIR:-$RUN_DIR/scanlists}  # step-04 scan lists, atlas catalogs and their frozen copies per submission
ATLAS_SC_BASE=${ATLAS_SC_BASE:-$RUN_DIR/atlas_sc} # step 04/05 outputs: <ATLAS_SC_BASE>/<DATASET><SC_SUFFIX>
QSIRECON_ATLASES=(4S156Parcels 4S256Parcels 4S456Parcels AAL116 Gordon333Ext Brainnetome246Ext)  # needed by the specs' own connectivity nodes; the SC used downstream comes from step 04
BINDS=(-B "$SCRATCH:$SCRATCH" -B "$GROUP_HOME:$GROUP_HOME" -B "$PIPE:$PIPE")
[ -n "${EXTRA_BIND:-}" ] && BINDS+=(-B "$EXTRA_BIND:$EXTRA_BIND")   # e.g. EXTRA_BIND=$OAK/mydata if data live elsewhere
[ -n "${OAK:-}" ] && [ -d "${OAK:-}" ] && BINDS+=(-B "$OAK:$OAK")

expand_path(){ local p=$1; p=${p//\$SCRATCH/$SCRATCH}; p=${p//\$GROUP_HOME/$GROUP_HOME}; p=${p//\$HOME/$HOME}; p=${p//\$OAK/${OAK:-}}; echo "$p"; }
n_rows(){ awk 'NR > 1 && NF' "$1" | wc -l; }
dataset_name(){ basename "$1" | sed -E 's/_sessions\.tsv$//; s/\.tsv$//'; }
# row_lock_dir <step>: per-row locks of a heavy step, shared by its array and its bigmem packs (common/task_lock.sh)
row_lock_dir(){ echo "$RUN_DIR/locks/rows_$(dataset_name "$CONFIG")/$1"; }
# clean_work_due <job name> / clean_work_done <job name> (2026-11-14): tools/retry_rows.py leaves the marker
# $LOG_DIR/clean_work/<job name>_<row> when it resubmits a row after a file-system incident (decision retry_clean,
# common/retry_policy.py): the task then drops its work folder (never finished outputs) before it starts, and removes
# the marker afterwards. Before, DWI retries resumed a possibly half-written work cache.
clean_work_due(){ [ -e "$LOG_DIR/clean_work/${1}_${SLURM_ARRAY_TASK_ID}" ]; }
clean_work_done(){ rm -f "$LOG_DIR/clean_work/${1}_${SLURM_ARRAY_TASK_ID}"; }

# read_row <config> <row>  ->  SUB SES BIDS BASE PRE
read_row(){
  local line
  line=$(awk -v r="$2" 'NR > 1 && NF {n++; if (n == r) {print; exit}}' "$1")
  [ -n "$line" ] || { echo "row $2 not found in $1" >&2; return 1; }
  set_row "$line"; resolve_pre
}
# Loops over all rows read the config once (2026-11-06): read_row per row starts one awk per row and took 30-45 s for
# 1000-1700 rows, all of it inside the relay lock. Use:  while IFS= read -r line; do set_row "$line"; ...; done < <(config_lines "$CONFIG")
config_lines(){ awk 'NR > 1 && NF' "$1"; }   # the data rows, in row order (same rows as n_rows / read_row)
# set_row <config line>  ->  SUB SES BIDS BASE PRE, as read_row (no subshell)
set_row(){
  IFS=$'\t' read -r SUB SES BIDS BASE <<< "$1"
  _expand_to BIDS "$BIDS"; _expand_to BASE "$BASE"; PRE=sub-${SUB}_ses-${SES}_space-ACPC
}
# resolve_pre: PRE of the current row from its QSIPrep output. QSIPrep keeps the acq-/run-/dir- entities of the raw DWI
# name (ExampleStudy sub-X_ses-Y_acq-DTI64_run-01_dwi -> sub-X_ses-Y_acq-DTI64_run-01_space-ACPC_desc-preproc_dwi), and
# QSIRecon keeps them too, so PRE is taken from the one preprocessed DWI of the session; before QSIPrep it is the plain
# sub-X_ses-Y_space-ACPC. One config row = one DWI series: QSIPrep merges the DWI runs of a session into one output by
# default; if it wrote several, PRE_N > 1 and qsiprep_done fails with a message (choose the series in the BIDS view).
# read_row calls it; loops that use set_row call it for the rows they look at (2026-11-10).
resolve_pre(){
  local m
  m=$(compgen -G "$BASE/qsiprep/sub-$SUB/ses-$SES/dwi/sub-${SUB}_ses-${SES}_*space-ACPC_desc-preproc_dwi.nii.gz" | sort || true)
  PRE_N=$(grep -c . <<< "$m" || true)
  if [ "$PRE_N" = 1 ]; then PRE=$(basename "$m" _desc-preproc_dwi.nii.gz); else PRE=sub-${SUB}_ses-${SES}_space-ACPC; fi
}
_expand_to(){ local p=$2; p=${p//\$SCRATCH/$SCRATCH}; p=${p//\$GROUP_HOME/$GROUP_HOME}; p=${p//\$HOME/$HOME}; p=${p//\$OAK/${OAK:-}}; printf -v "$1" '%s' "$p"; }

# check_one_session_per_base <config>: stop if two sessions of one subject share a base_dir. Each session gets its own
# anatomical space; the QSIPrep anatomy (qsiprep/sub-X/anat), the FreeSurfer folder (sub-X) and the work folders carry
# no session label, so two sessions in one base_dir would overwrite each other's anatomy.
check_one_session_per_base(){
  local r=0 k line bad=0
  local -A seen=()
  while IFS= read -r line; do
    r=$((r + 1)); set_row "$line"
    k="$SUB|$BASE"
    if [ -n "${seen[$k]+x}" ]; then
      echo "rows ${seen[$k]} and $r: sub-$SUB has two sessions in one base_dir ($BASE)"; bad=1
    else seen[$k]=$r; fi
  done < <(config_lines "$1")
  [ $bad = 0 ] || { echo "each session needs its own base_dir (column 4 of $1)"; return 1; }
}

# t1_file: raw T1w of the current row (sub-X_ses-Y_T1w.nii.gz, else the first *_T1w.nii* of the session's anat folder)
t1_file(){
  local f=$BIDS/sub-$SUB/ses-$SES/anat/sub-${SUB}_ses-${SES}_T1w.nii.gz
  [ -e "$f" ] || f=$(compgen -G "$BIDS/sub-$SUB/ses-$SES/anat/*_T1w.nii*" | sort | head -1 || true)
  echo "$f"
}
# n_shells: non-zero shells of the current row (b > 50, rounded to the nearest 100, as in the lab pipeline), from the
# QSIPrep bval or, before step 01 has run, from the raw bval files of the session
n_shells(){
  local f=$BASE/qsiprep/sub-$SUB/ses-$SES/dwi/${PRE}_desc-preproc_dwi.bval
  [ -f "$f" ] || f=$(compgen -G "$BIDS/sub-$SUB/ses-$SES/dwi/*_dwi.bval" | tr '\n' ' ' || true)
  [ -n "${f// /}" ] || { echo 0; return 0; }
  # shellcheck disable=SC2086
  cat $f | tr -s ' \t' '\n' | awk '$1 > 50 {print int(($1 + 50) / 100)}' | sort -u | wc -l
}
# b_scheme: "shelled" or "unshelled" for the current row (2026-11-12, ExampleStudy protocol C: 24-26 volumes, one b0, a
# different b-value for almost every direction, 50-1400). Shelled = at least UNSHELLED_FRAC (0.8) of the diffusion
# weighted volumes (b > 50) lie on b-values (rounded to the nearest 100) that have UNSHELLED_MIN_DIRS (6) or more
# volumes. Unshelled scans cannot use eddy (it predicts each volume from the other directions of its shell: QSIPrep
# stopped in eddy for all of them) nor MRtrix CSD (needs many directions per b-value): QSIPrep uses SHORELine head
# motion correction instead (--hmc-model, HMC_UNSHELLED), the reconstruction is DSI Studio GQI only (model-free, any
# q-space sampling) and the MRtrix and FreeSurfer (ACT) steps are skipped for the row. Same bval source as n_shells.
b_scheme(){
  local f=$BASE/qsiprep/sub-$SUB/ses-$SES/dwi/${PRE}_desc-preproc_dwi.bval
  [ -f "$f" ] || f=$(compgen -G "$BIDS/sub-$SUB/ses-$SES/dwi/*_dwi.bval" | tr '\n' ' ' || true)
  [ -n "${f// /}" ] || { echo shelled; return 0; }
  # shellcheck disable=SC2086
  cat $f | tr -s ' \t' '\n' | awk -v m="${UNSHELLED_MIN_DIRS:-6}" -v q="${UNSHELLED_FRAC:-0.8}" '
    $1 > 50 {c[int(($1 + 50) / 100)]++; n++}
    END {for (k in c) if (c[k] >= m) s += c[k]; print (n == 0 || s >= q * n) ? "shelled" : "unshelled"}'
}
unshelled_row(){ [ "$(b_scheme)" = unshelled ]; }

# ---- "is this step finished for the current row" checks ----
# qsiprep_dwi_found: the one preprocessed DWI of the session exists (PRE set by resolve_pre). Only part of the output.
qsiprep_dwi_found(){
  resolve_pre
  if [ "$PRE_N" -gt 1 ]; then
    echo "sub-$SUB ses-$SES: $PRE_N preprocessed DWI series in $BASE/qsiprep/sub-$SUB/ses-$SES/dwi; one config row needs one DWI series (keep one in the BIDS view)" >&2
    return 1
  fi
  [ -s "$BASE/qsiprep/sub-$SUB/ses-$SES/dwi/${PRE}_desc-preproc_dwi.nii.gz" ]
}
# qsiprep_done = qsiprep_outputs_complete: every QSIPrep output a later step reads exists (DWI + gradients, mask,
# reference, anatomy and the MNI transform of step 04). The one test of "QSIPrep finished" everywhere (submit, run_all,
# relay, the "already complete" branch of the task, the bigmem packs, QSIRecon's wait), since 2026-11-10: before,
# only the preprocessed DWI was tested there, so a row whose DWI existed but whose anatomy or transform was missing
# (ExampleStudy row 1473) counted as done, was never rerun and failed later in QSIRecon / step 04. Such a row is now "to do":
# qsiprep.sbatch removes the partial output (CLEAN_INCOMPLETE_OUTPUTS) and runs QSIPrep again. Also lets
# qsiprep.sbatch accept a run whose only failure is the HTML report.
qsiprep_outputs_complete(){
  qsiprep_dwi_found || return 1
  local d=$BASE/qsiprep/sub-$SUB/ses-$SES/dwi a=$BASE/qsiprep/sub-$SUB/anat f
  for f in "$d/${PRE}_desc-preproc_dwi.bval" "$d/${PRE}_desc-preproc_dwi.bvec" "$d/${PRE}_desc-brain_mask.nii.gz" \
           "$d/${PRE}_dwiref.nii.gz" "$a/sub-${SUB}_space-ACPC_desc-preproc_T1w.nii.gz" \
           "$a/sub-${SUB}_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5"; do
    [ -s "$f" ] || { echo "sub-$SUB ses-$SES: preprocessed DWI found but QSIPrep output incomplete, missing $f" >&2; return 1; }
  done
}
qsiprep_done(){ qsiprep_outputs_complete; }
# qsiprep_outputs_intact (2026-11-14): the outputs exist AND are not cut short: every .nii.gz passes gzip -t and the
# bval / bvec hold the same number of directions. Costs seconds (the DWI is read once), so it is NOT part of
# qsiprep_done (called for every row by submit / status / relay); qsiprep.sbatch runs it only when it is about to take
# an existing output as finished (a kill while QSIPrep wrote its last files left them non-empty but truncated).
qsiprep_outputs_intact(){
  local d=$BASE/qsiprep/sub-$SUB/ses-$SES/dwi a=$BASE/qsiprep/sub-$SUB/anat f nb nv
  for f in "$d/${PRE}_desc-preproc_dwi.nii.gz" "$d/${PRE}_desc-brain_mask.nii.gz" "$d/${PRE}_dwiref.nii.gz" \
           "$a/sub-${SUB}_space-ACPC_desc-preproc_T1w.nii.gz"; do
    gzip -t "$f" 2>/dev/null || { echo "sub-$SUB ses-$SES: damaged (gzip -t failed): $f" >&2; return 1; }
  done
  nb=$(wc -w < "$d/${PRE}_desc-preproc_dwi.bval")
  nv=$(awk 'NR == 1 {print NF}' "$d/${PRE}_desc-preproc_dwi.bvec")
  [ "$nb" -gt 0 ] && [ "$nb" = "$nv" ] || { echo "sub-$SUB ses-$SES: bval ($nb) and bvec ($nv) directions differ" >&2; return 1; }
}
fs_done(){ grep -q "finished without error" "$BASE/$FS_DIRNAME/sub-$SUB/scripts/recon-all.log" 2>/dev/null; }
# The streamlines are kept once (2026-11-02): after step 04 the work-folder copy is removed (atlas_sc.sbatch,
# keep_one_streamline_copy); the DSI Studio trk is first moved next to the fib, the MRtrix tck.gz is already there.
dsi_trk(){ { compgen -G "$BASE/work_qsirecon/$DSI_OUT_NAME/sub-$SUB/qsirecon_1_2_wf/*/*/tractography/tracking/*.trk.gz" ||
             compgen -G "$BASE/qsirecon_out/$DSI_OUT_NAME/derivatives/*/sub-$SUB/ses-$SES/dwi/${PRE}_model-gqi_streamlines.trk.gz"; } | head -1; }
dsi_done(){ compgen -G "$BASE/qsirecon_out/$DSI_OUT_NAME/derivatives/*/sub-$SUB/ses-$SES/dwi/*_connectivity.mat" > /dev/null && [ -n "$(dsi_trk)" ]; }
mr_tck(){ { compgen -G "$BASE/work_qsirecon/$MR_OUT_NAME/sub-$SUB/qsirecon_1_2_wf/*/*/track_ifod2/tractography/tracked.tck" ||
            compgen -G "$BASE/work_qsirecon/$MR_OUT_NAME/sub-$SUB/qsirecon_1_2_wf/act_fsl/recon/track_ifod2/tractography/tracked.tck" ||
            compgen -G "$BASE/qsirecon_out/$MR_OUT_NAME/derivatives/*/sub-$SUB/ses-$SES/dwi/${PRE}_model-ifod2_streamlines.tck.gz"; } | head -1; }
# keep_one_streamline_copy: after step 04 of the current row (CLEAN_RECON_WORK=1), keep the streamlines only in the
# QSIRecon derivatives and remove the QSIRecon work folders of this scan (about 25 GB per scan)
keep_one_streamline_copy(){
  local d w t dst
  for d in "$DSI_OUT_NAME" ${MR_OUT_NAMES:-$MR_OUT_NAME}; do
    w=$BASE/work_qsirecon/$d/sub-$SUB; [ -d "$w" ] || continue
    # only finished QSIRecon runs (a run still tracking in this folder must never lose it)
    if [ "$d" = "$DSI_OUT_NAME" ]; then dsi_done || continue; else MR_OUT_NAME=$d mr_done || continue; fi
    dst=$(compgen -G "$BASE/qsirecon_out/$d/derivatives/*/sub-$SUB/ses-$SES/dwi" | head -1); [ -n "$dst" ] || continue
    if [ "$d" = "$DSI_OUT_NAME" ]; then
      t=$(compgen -G "$w/qsirecon_1_2_wf/*/*/tractography/tracking/*.trk.gz" | head -1)
      [ -n "$t" ] && { cp "$t" "$dst/${PRE}_model-gqi_streamlines.trk.gz.part" && mv "$dst/${PRE}_model-gqi_streamlines.trk.gz.part" "$dst/${PRE}_model-gqi_streamlines.trk.gz" || continue; }
    else
      t=$(compgen -G "$w/qsirecon_1_2_wf/*/*/track_ifod2/tractography/tracked.tck" "$w/qsirecon_1_2_wf/act_fsl/recon/track_ifod2/tractography/tracked.tck" 2>/dev/null | head -1)
      if [ -n "$t" ] && [ ! -s "$dst/${PRE}_model-ifod2_streamlines.tck.gz" ]; then   # FSL route: QSIRecon wrote no copy
        gzip -c "$t" > "$dst/${PRE}_model-ifod2_streamlines.tck.gz.part" && mv "$dst/${PRE}_model-ifod2_streamlines.tck.gz.part" "$dst/${PRE}_model-ifod2_streamlines.tck.gz" || continue
      fi
    fi
    rm -rf "${w:?}" && echo "removed the QSIRecon work folder $w (streamlines kept in $dst)"
  done
}
mr_sift(){ compgen -G "$BASE/qsirecon_out/$MR_OUT_NAME/derivatives/*/sub-$SUB/ses-$SES/dwi/*_model-sift2_streamlineweights.csv" | head -1; }
mr_done(){ [ -n "$(mr_tck)" ] && [ -n "$(mr_sift)" ] && grep -q -- "tckgen -act" "$BASE/qsirecon_out/$MR_OUT_NAME/commands_sub-${SUB}_ses-${SES}.txt" 2>/dev/null; }

# ---- run_all.sh relay (RELAY=1): each job submits the next step of its own scan when it ends ----
# relay_on_exit <event>: called near the top of a job script; when the job ends, tools/relay.sh submits the steps this
# success unlocks for the same scan and, if no other job of the dataset is left, aggregates (step 05) and writes the
# report. Nothing is done after a failure (a failed step is never resubmitted automatically) or a preemption (the job
# is requeued and ends again later).
# Every job (relay or not) also retries right-sizing that Slurm refused at the submit limit when it ends: a job that
# ends frees a place in the queue (tools/rightsize_array.py catchup: at most once per 10 min per user, usually nothing).
relay_on_exit(){
  if [ "${RELAY:-0}" != 1 ]; then
    trap 'rc=$?; python3 "$PIPE/tools/rightsize_array.py" catchup 2>/dev/null || true; exit $rc' EXIT
    return 0
  fi
  RELAY_EVENT=$1
  trap 'RELAY_PREEMPTED=1; exit 143' TERM
  trap 'rc=$?; [ "${RELAY_PREEMPTED:-0}" = 1 ] || bash "$PIPE/tools/relay.sh" "$RELAY_EVENT" "$SLURM_ARRAY_TASK_ID" "$rc" || true; python3 "$PIPE/tools/rightsize_array.py" catchup 2>/dev/null || true; exit $rc' EXIT
}
# ds_lock / ds_unlock: one relay decision at a time per dataset (mkdir is atomic), so the duplicate check of
# submit_array sees jobs another relay has just submitted. The holder refreshes the lock before each decision
# (ds_lock_touch); a lock not refreshed for 10 min is left over and removed. ds_lock waits up to LOCK_WAIT seconds
# (default 120) and then returns 1. A relay that cannot get the lock queues its decision instead of dropping it
# ($RUN_DIR/locks/<DATASET>.pending, tools/relay.sh); the holder makes the queued decisions before it lets go.
# (2026-11-06: before this, a relay gave up after 10 min and its scan stalled; 220 relays did so in bursts of job ends.)
ds_lock(){
  local i
  for i in $(seq 1 $(( (${LOCK_WAIT:-120} + 4) / 5 ))); do
    ds_trylock && return 0
    sleep 5
  done
  echo "lock busy: $LOCKD"; return 1
}
ds_trylock(){
  LOCKD=$RUN_DIR/locks/$(dataset_name "$CONFIG").lock; mkdir -p "$RUN_DIR/locks"
  if mkdir "$LOCKD" 2>/dev/null; then echo "${SLURM_JOB_ID:-$$} $(hostname)" > "$LOCKD/owner"; return 0; fi
  if [ -n "$(find "$LOCKD" -maxdepth 0 -mmin +10 2>/dev/null)" ]; then
    echo "removing a lock not refreshed for 10 min ($(cat "$LOCKD/owner" 2>/dev/null))"; rm -rf "$LOCKD"
  fi
  return 1
}
ds_lock_touch(){ touch "$LOCKD" 2>/dev/null || true; }
ds_unlock(){ rm -rf "${LOCKD:?}"; }
# processing jobs of this dataset still queued or running: names end in _<DATASET> (step 04: atlas_sc_<DATASET>[_fsl]).
# Not counted (2026-11-14): the finish job (dwi_finish_*) and the Box / QC jobs it submits (box_dwi_*, qc_dwi_*):
# a Box staging of an earlier batch still running made the last job of the next batch think it was not the last, and
# then nothing finished that batch.
dataset_jobs(){
  # the step job names of this dataset, matched exactly (2026-11-14: a suffix match on _<DS> let dataset "final" wait
  # for the jobs of "earlier run"); the finish, Box and QC jobs are not steps
  local ds n names=(); ds=$(dataset_name "$CONFIG")
  for n in qsiprep qsiprep_pack fs732_dwi qsirecon_dsi mr_ss3t_hsvs_fs732 mr_msmt_hsvs_fs732 mr_ss3t_fsl mr_msmt_fsl \
           ${MR_OUT_NAME:+mr_$MR_OUT_NAME} atlas_sc; do names+=("${n}_$ds"); done
  sched_dataset_jobs "${names[@]}" "atlas_sc_${ds}_fsl"
}
status_file(){ sched_status_file "$RUN_DIR/reports" "$(dataset_name "$1")$SC_SUFFIX" dwi; }   # reports/<DS>[_fsl]_dwi_status.txt
# --constraint off the lab's slow node classes (common/sched.sh sched_node_constraint, the same in every pipeline;
# AVOID_SLOW_NODES=0 turns it off). Never --exclude.
node_constraint(){ sched_node_constraint; }

# ---- pre-flight and automatic QC (2026-11-02, after the fMRI pipeline) ----
in_qsirecon(){ apptainer exec --cleanenv --env "SCRATCH=$SCRATCH,GROUP_HOME=$GROUP_HOME,FIVETT=$FIVETT,FS_DIRNAME=$FS_DIRNAME" \
  "${BINDS[@]}" "$QSIRECON_IMG" "$@"; }
# preflight <config> [report.tsv]: raw DWI checks (tools/check_raw_dwi.py); exit 1 on any ERROR
preflight(){ in_qsirecon python "$PIPE/tools/check_raw_dwi.py" "$1" ${2:+--report "$2"} ${ROWS:+--rows "$ROWS"}; }
# run_qc <config>: automatic QC of everything finished (tools/qc_dwi.py) -> $RUN_DIR/qc/<DATASET>[_fsl]/
run_qc(){
  local ds out; ds=$(dataset_name "$1")$SC_SUFFIX; out=$RUN_DIR/qc/$ds
  in_qsirecon python "$PIPE/tools/qc_dwi.py" "$1" --out "$out" --sc-root "${ATLAS_SC_ROOT:-$ATLAS_SC_BASE/$ds}"
  # contact sheets of the review list for the AI picture review (common/README.md rule 6, same as fMRI): local only,
  # $RUN_DIR/qc_sheets/<DATASET>/ (never inside the QC folder, which goes to Box). Python with Pillow = the lab env.
  ( set +u; source "${FMRI_PIPELINE:-$(dirname "$PIPE")/fmriprep_nilearn_HPC_pipeline}/pyenv.sh" >/dev/null 2>&1
    rm -rf "$RUN_DIR/qc_sheets/$ds"
    python3 "$PIPE/common/qc_contact_sheets.py" --list "$out/ai_review_list.tsv" --qc-dir "$out" \
      --reviewed "$out/ai_review.tsv" --crop none --out "$RUN_DIR/qc_sheets/$ds" ) \
    || echo "WARNING: qc_contact_sheets.py failed (run it by hand: common/qc_contact_sheets.py --help)" >&2
}

# ---- processing log (common/README.md rule 12): $RUN_DIR/reports/<DATASET>[_fsl]_processing_log.md ----
# Plain-language record of the run: one entry per stage (time, step, counts) and, the first time a step appears, its
# notes from common/step_notes.txt (what it does, what changes in the data, why, limitation). Never fails the caller;
# nothing is written with DRY_RUN=1.
#   steplog <config> --step <key of step_notes.txt> [--event submitted|done|stopped|...] [--detail "text"]...
steplog(){
  local cfg=$1 ds; shift
  [ "${DRY_RUN:-0}" = 1 ] && return 0
  ds=$(dataset_name "$cfg")$SC_SUFFIX
  python3 "$PIPE/common/step_log.py" log --pipeline dwi --log "$RUN_DIR/reports/${ds}_processing_log.md" --dataset "$ds" \
    "$@" > /dev/null || true
}

# ---- submission ----
in_rows(){ [ -z "${ROWS:-}" ] || [[ ",$ROWS," == *",$1,"* ]]; }   # ROWS=1,3 limits a submission to those rows
# ROWS may also name a file of row numbers (common/row_lists.py rows; 2026-11-10: ROWS=<file> reached
# tools/check_raw_dwi.py as text and stopped run_all.sh with a ValueError). normalize_rows turns it into the comma list
# every step uses and stops on anything else, so a wrong ROWS never selects nothing or everything by mistake.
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
# Excluded sessions (2026-11-10): rows listed in the config's exclusion file get no new job from any step (run_all.sh,
# the retries of earlier rounds, the relay, every submit script). Default file: <config without .tsv>_excluded.tsv next
# to the config (config/ExampleStudy_sessions.tsv -> config/ExampleStudy_sessions_excluded.tsv); EXCLUDED_SESSIONS=<file> overrides,
# EXCLUDED_SESSIONS=none turns it off. Format: common/row_lists.py. Outputs that already exist stay in the reports, the
# aggregate and the Box version (processed data are never left out). Before, the file was only read by people: the
# automatic retries brought held rows back (ExampleStudy rows 816, 1530) unless RETRY_FAILED=0 was set.
excluded_file(){ case "${EXCLUDED_SESSIONS:-}" in none) ;; "") echo "${1%.tsv}_excluded.tsv" ;; *) echo "$EXCLUDED_SESSIONS" ;; esac; }
# load_excluded <config>: read the exclusion file into _EXCL (comma list, empty: none) once per process; status 1 on a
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
# One step only (2026-11-12): a "step" column in the exclusion file (qsiprep, freesurfer, dsi, mrtrix, sc) holds a row
# back from that step alone, e.g. MRtrix failing every time while the DSI Studio results are fine (ExampleStudy row 1133).
# load_excluded_step <config> <step>: whole-session rows + rows of that step, cached per step in _EXCLS_<step>.
load_excluded_step(){
  local v="_EXCLS_$2" f
  [ "${!v+set}" = set ] && [ "${_EXCLS_FOR:-}" = "$1" ] && return 0
  [ "${_EXCLS_FOR:-}" = "$1" ] || { for f in $(compgen -v _EXCLS_ || true); do [ "$f" = _EXCLS_FOR ] || unset "$f"; done; _EXCLS_FOR=$1; }
  f=$(excluded_file "$1"); printf -v "$v" '%s' ""
  if [ -n "$f" ] && [ -s "$f" ]; then
    printf -v "$v" '%s' "$(python3 "$PIPE/common/row_lists.py" excluded "$1" "$f" "$2")" ||
      { echo "exclusion file $f could not be read (see above)" >&2; unset "$v"; return 1; }
  fi
}
# row_excluded <row> [<step>]: is this row of $CONFIG excluded (as a whole session, or from <step>; the submit scripts
# set EXCL_STEP)? Stops the script on a malformed exclusion file (submitting rows that a person held back is worse than
# submitting nothing).
row_excluded(){
  local step=${2:-${EXCL_STEP:-}}
  if [ -n "$step" ]; then
    load_excluded_step "$CONFIG" "$step" || { echo "stopping: fix the exclusion file first" >&2; exit 1; }
    local v="_EXCLS_$step"; [[ ",${!v}," == *",$1,"* ]]; return
  fi
  load_excluded "$CONFIG" || { echo "stopping: fix the exclusion file first" >&2; exit 1; }
  [[ ",$_EXCL," == *",$1,"* ]]
}
queued_rows(){ { squeue --me -h -r -n "$1" -o "%K" 2>/dev/null | grep -E '^[0-9]+$' | sort -u; } || true; }   # never fails (set -e / pipefail callers)
# submit_array <sbatch file> <job name> <row...>
#   env: STATUS_ONLY=1 (report only), MAX_CONCURRENT (default 400, as the fMRI pipeline; the job cap is the real limit), DEPENDENCY (passed to --dependency),
#        PARTITION / CPUS / MEM / TIME_LIMIT / REQUEUE=1 (override the #SBATCH defaults of the sbatch file)
submit_array(){
  local sb=$1 name=$2; shift 2
  local q todo=() r
  q=" $(queued_rows "$name" | tr '\n' ' ') "
  if [ -n "${CONFIG:-}" ]; then   # rows of the exclusion file never get a job, whoever calls (the submit loops say so; EXCL_STEP = this step)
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
  local part tl=${TIME_LIMIT:-} mem=${MEM:-} cons
  part=${PARTITION:-$(sed -n 's/^#SBATCH --partition=//p' "$sb" | head -n 1)}
  # retry rounds (RETRY_ROUND=1, set by the finish job): twice the time (at most 47 h) and 1.5 x the memory of this
  # step's request (common/sched.sh sched_retry_resources, the one rule of every lab pipeline, 2026-11-14)
  if [ "${RETRY_ROUND:-0}" = 1 ]; then
    tl=${tl:-$(sed -n 's/^#SBATCH --time=//p' "$sb" | head -n 1)}; mem=${mem:-$(sed -n 's/^#SBATCH --mem=//p' "$sb" | head -n 1)}
    if [ -n "$tl" ] && [ -n "$mem" ]; then read -r tl mem < <(sched_retry_resources "$tl" "$mem") || true; fi
  fi
  [ -n "$mem" ] && opts+=(--mem="$mem")
  [ -n "$tl" ] && opts+=(--time="$tl")
  cons=${CONSTRAINT:-}; [ -z "$cons" ] && cons=$(node_constraint "$part")
  [ -n "$cons" ] && opts+=(--constraint="$cons")
  [ "${REQUEUE:-0}" = 1 ] && opts+=(--requeue)
  mkdir -p "$LOG_DIR"
  local jid; jid=$(sbatch "${opts[@]}" "$sb")
  echo "submitted $name rows ${todo[*]} as job $jid"
  # right-size (RIGHTSIZE=1, default): once enough tasks of this step and dataset (same job name, earlier arrays, or 10
  # rows of this one spread over the submitted rows) have COMPLETED, a small job lowers the time limit and memory of the
  # still PENDING tasks to what was used (x2 time, x1.5 + 2 GB memory); only lowers, never raises, and only rows whose
  # scan is not larger (raw T1w bytes and DWI bytes, $LOG_DIR/task_sizes.tsv from tools/scan_sizes.py) than a finished
  # one. Log: $LOG_DIR/rightsize_log.tsv.
  if [ "${RIGHTSIZE:-1}" = 1 ] && [ ${#todo[@]} -gt 10 ] && [ -z "${DEPENDENCY:-}" ]; then
    local prev; prev=$( { [ -s "$LOG_DIR/pipeline_jobs.tsv" ] && awk -F'\t' -v n="$name" '$2==n{print $3}' "$LOG_DIR/pipeline_jobs.tsv" | paste -sd, -; } || true)
    { python3 "$PIPE/tools/scan_sizes.py" --config "$CONFIG" --array "$jid" --rows "$(IFS=,; echo "${todo[*]}")" >> "$LOG_DIR/task_sizes.tsv" &&
      python3 "$PIPE/tools/rightsize_array.py" watch --array "$jid" --measure "$prev" \
        --first-tasks "$(IFS=,; echo "${todo[*]}")" --sizes "$LOG_DIR/task_sizes.tsv" --log "$LOG_DIR/rightsize_log.tsv" \
        --logdir "$LOG_DIR"; } || echo "  rightsize: not set up (the array keeps its requests)"
  fi
  echo -e "$(date '+%F %T')\t$name\t$jid\trows ${todo[*]}\t$CONFIG" >> "$LOG_DIR/pipeline_jobs.tsv"
}

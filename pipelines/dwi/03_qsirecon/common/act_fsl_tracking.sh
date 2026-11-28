#!/bin/bash
# FIVETT=fsl: MRtrix ACT tractography with a five-tissue image from FSL (FAST + FIRST) instead of FreeSurfer (HSVS).
# Called by qsirecon.sbatch after QSIRecon has run the CSD-only spec (fiber orientation distributions).
# Needs from the caller (exported): PIPE BASE SUB SES PRE OUT WORK, SLURM_CPUS_PER_TASK, L_SCRATCH. QSIRECON_IMG and BINDS
# come from lib/common.sh, which is sourced here (bash arrays such as BINDS are not inherited by a child process).
# DRY_RUN=1 checks all inputs and prints the commands without running them (usable on a login node).
#   1. 5ttgen fsl on QSIPrep's ACPC T1 (not skull-stripped) with QSIPrep's brain mask (-mask): FAST for the tissue
#      classes, FIRST for subcortical grey matter. Runs on a configured host with MRtrix and FSL,
#      because the QSIRecon image has no FSL and the QSIPrep image has no FIRST.
#      The image is already in ACPC space, like the DWI, so no registration is needed.
#   2. tckgen and tcksift2 in the QSIRecon image (MRtrix 3.0.4) with exactly the options QSIRecon uses for
#      mrtrix_singleshell_ss3t_ACT-hsvs (iFOD2, 10M streamlines, backtrack, crop_at_gmwmi, 30-250 mm, power 0.33,
#      dynamic seeding on the WM FOD). Only the -act image differs.
# Outputs mimic the QSIRecon layout so lib/common.sh (mr_tck, mr_sift, mr_done) and step 04 work unchanged:
#   <WORK>/qsirecon_1_2_wf/act_fsl/recon/track_ifod2/tractography/tracked.tck
#   <OUT>/derivatives/qsirecon-*/sub-<id>/ses-<n>/dwi/<PRE>_model-sift2_streamlineweights.csv and <PRE>_desc-fsl_5tt.nii.gz
#   commands appended to <OUT>/commands_sub-<id>_ses-<n>.txt
# TCK_SELECT (default 10000000) can be lowered for a quick test.
set -euo pipefail
: "${PIPE:?}" "${BASE:?}" "${SUB:?}" "${SES:?}" "${PRE:?}" "${OUT:?}" "${WORK:?}"
. "$PIPE/lib/common.sh"
NT=$(job_threads)   # one fewer than the CPUs (lib/common.sh)
SELECT=${TCK_SELECT:-10000000}
T1=$BASE/qsiprep/sub-$SUB/anat/sub-${SUB}_space-ACPC_desc-preproc_T1w.nii.gz
MASK=$BASE/qsiprep/sub-$SUB/anat/sub-${SUB}_space-ACPC_desc-brain_mask.nii.gz
FOD=$(compgen -G "$WORK/qsirecon_1_2_wf/*/*/*_csd/intensity_norm/*_wm_mtnorm.mif" | head -1 || true)
DER=$(compgen -G "$OUT/derivatives/qsirecon-*/sub-$SUB/ses-$SES/dwi" | head -1 || true)
for f in "$T1" "$MASK" "$FOD"; do [ -s "$f" ] || { echo "missing input: ${f:-WM FOD from the CSD-only QSIRecon run}"; exit 1; }; done
[ -n "$DER" ] || { echo "no QSIRecon derivatives folder for sub-$SUB ses-$SES in $OUT"; exit 1; }
TD=$WORK/qsirecon_1_2_wf/act_fsl/recon
mkdir -p "$TD/five_tt" "$TD/track_ifod2/tractography" "$TD/track_ifod2/tck_sift2"
FTT=$TD/five_tt/5tt_fsl.nii.gz
RUN=(apptainer exec --cleanenv "${BINDS[@]}" -B "$L_SCRATCH:$L_SCRATCH" "$QSIRECON_IMG")
CMDS=$OUT/commands_sub-${SUB}_ses-${SES}.txt
if [ "${DRY_RUN:-0}" = 1 ]; then
  echo "DRY_RUN: inputs found"; printf '  %s\n' "T1    $T1" "MASK  $MASK" "FOD   $FOD" "DER   $DER" "5TT   $FTT" "RUN   ${RUN[*]}"
  echo "  5ttgen fsl $T1 $FTT -mask $MASK -nthreads $NT   (modules biology mrtrix/3.0.3 fsl/6.0.7.10)"
  echo "  tckgen -act $FTT ... -seed_dynamic $FOD -select $SELECT $FOD tracked.tck"
  echo "  tcksift2 -act $FTT ... tracked.tck $FOD weights.txt -> $DER/${PRE}_model-sift2_streamlineweights.csv"
  exit 0
fi
echo "[$(date)] FIVETT=fsl sub-$SUB ses-$SES  T1=$T1  FOD=$FOD  select=$SELECT"

# 1. five-tissue image with FSL
if [ ! -s "$FTT" ]; then
  S=$L_SCRATCH/5ttgen_fsl_${SLURM_JOB_ID:-$$}; rm -rf "$S"
  ( command -v 5ttgen >/dev/null && command -v fslmaths >/dev/null || { echo "MRtrix and FSL are required" >&2; exit 1; }
    5ttgen fsl "$T1" "$FTT.tmp.nii.gz" -mask "$MASK" -nthreads "$NT" -scratch "$S" -force ) 2>&1 | grep -v "mesa\|^-*$\|Lmod Warning\|dependent module" || true
  [ -s "$FTT.tmp.nii.gz" ] || { echo "5ttgen fsl produced no image"; exit 2; }
  mv "$FTT.tmp.nii.gz" "$FTT"; rm -rf "$S"
  echo "5ttgen fsl $T1 $FTT -mask $MASK  (mrtrix/3.0.3, fsl/6.0.7.10)" >> "$CMDS"
fi
SZ=$("${RUN[@]}" bash -c "5ttcheck '$FTT' -quiet && mrinfo '$FTT' -size")
echo "five-tissue image (FSL): $SZ"
echo "$SZ" | awk '{exit !($1 > 100 && $2 > 100 && $3 > 100 && $4 == 5)}' || { echo "five-tissue image is not brain-sized with 5 volumes"; exit 2; }

# 2. tracking and SIFT2, options as in QSIRecon's command.txt for the HSVS spec
TR=$TD/track_ifod2/tractography
if [ ! -s "$TR/tracked.tck" ]; then
  rm -f "$TR/tracked.tck.tmp.tck" "$TR/out_seeds.nii.gz"   # left by an interrupted (preempted) run
  C="tckgen -act $FTT -algorithm iFOD2 -backtrack -crop_at_gmwmi -maxlength 250.000000 -minlength 30.000000 -samples 4 -nthreads $NT -output_seeds out_seeds.nii.gz -power 0.330000 -quiet -seed_dynamic $FOD -select $SELECT $FOD tracked.tck.tmp.tck"
  echo "[$(date)] $C"
  "${RUN[@]}" bash -c "cd '$TR' && $C" && mv "$TR/tracked.tck.tmp.tck" "$TR/tracked.tck"
  echo "${C/tracked.tck.tmp.tck/tracked.tck}" >> "$CMDS"
fi
SF=$TD/track_ifod2/tck_sift2
W=$DER/${PRE}_model-sift2_streamlineweights.csv
if [ ! -s "$W" ]; then
  rm -f "$SF/weights.txt" "$SF/${PRE}_mu.txt"   # left by an interrupted (preempted) run
  C="tcksift2 -act $FTT -nthreads $NT -out_mu ${PRE}_mu.txt $TR/tracked.tck $FOD weights.txt"
  echo "[$(date)] $C"
  "${RUN[@]}" bash -c "cd '$SF' && $C"
  cp "$SF/weights.txt" "$W.tmp" && mv "$W.tmp" "$W"
  echo "$C" >> "$CMDS"
fi
cp -n "$FTT" "$DER/${PRE}_desc-fsl_5tt.nii.gz"
echo "[$(date)] act_fsl_tracking done: $TR/tracked.tck, $W"

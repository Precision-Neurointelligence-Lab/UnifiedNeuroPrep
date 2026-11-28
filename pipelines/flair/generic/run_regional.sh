#!/usr/bin/env bash
set -euo pipefail
[ "$#" -eq 11 ] || {
    echo "usage: run_regional.sh T1 FLAIR TAG SESSION BASE STUDY WORK RUN FS_SOURCE LICENSE THREADS" >&2
    exit 2
}
PIPE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export PIPE
export UNP_T1=$1 UNP_FLAIR=$2 UNP_TAG=$3 UNP_SESSION=$4 UNP_BASE=$5
export UNP_STUDY=$6 UNP_WORK=$7 UNP_RUN=$8 UNP_FS_SOURCE=$9
export FS_LICENSE=${10} FS_THREADS=${11}
source "$PIPE/01_wmh/session_env.sh"
load_manifest_input
load_fsl
load_freesurfer

mkdir -p "$UNP_BASE/lst_ai" "$UNP_WORK"
[ -s "$UNP_BASE/wmh_mask.nii.gz" ] && [ -s "$UNP_BASE/wmh_prob.nii.gz" ] || {
    echo "LST-AI WMH mask or probability image is missing" >&2; exit 1;
}
ln -sfn ../wmh_mask.nii.gz "$UNP_BASE/lst_ai/wmh_mask.nii.gz"
ln -sfn ../wmh_prob.nii.gz "$UNP_BASE/lst_ai/wmh_prob.nii.gz"
printf '%s\n' 'greedy_affine_jitter=0' > "$UNP_BASE/lst_ai/lst_ai_method.txt"

bash "$PIPE/01_wmh/freesurfer.sh"
bash "$PIPE/01_wmh/regional_stats.sh"
bash "$PIPE/01_wmh/qc_session.sh"

for product in wmh_summary.csv wmh_bullseye_stats.csv wmh_jhu_stats.csv wmh_mni_lobar_stats.csv; do
    [ -s "$UNP_BASE/regional_stats/$product" ] || {
        echo "FLAIR regional analysis did not produce $product" >&2; exit 1;
    }
done
[ -s "$UNP_BASE/qc/qc_metrics.json" ] || {
    echo "FLAIR registration QC did not produce qc_metrics.json" >&2; exit 1;
}

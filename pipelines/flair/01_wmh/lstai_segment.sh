#!/bin/bash
# Ported from original/scripts/01_lstai_segment.sh (lab WMH pipeline, release 2026-10-26). Method unchanged. Changes: no
# #SBATCH header (run by 01_wmh/wmh_session.sbatch), settings and the config row from 01_wmh/session_env.sh,
# helpers from $PIPE/01_wmh/. LST-AI's own CPU threads limited to LSTAI_THREADS (the job also runs recon-all).
# ============================================================
# Step 1: LST-AI WMH segmentation
# - Runs the existing LST-AI Singularity image on staged T1w + FLAIR
# - Protects first-time HD-BET weight initialization with a shared lock
# - Publishes validated native-FLAIR probability and binary lesion maps
# Run by 01_wmh/wmh_session.sbatch (CONFIG, SLURM_ARRAY_TASK_ID = config row).
# ============================================================

set -euo pipefail
source "${PIPE:?}/01_wmh/session_env.sh"

load_fsl

command -v singularity >/dev/null || { echo "ERROR: singularity is not available"; exit 1; }
command -v fslhd >/dev/null || { echo "ERROR: fslhd not found after loading ${FSL_MODULE}"; exit 1; }
[ -s "${LSTAI_SIF}" ] || { echo "ERROR: LST-AI image is missing or empty: ${LSTAI_SIF}"; exit 1; }
case "${LSTAI_REGISTRATION_THREADS:-}" in
    ''|*[!0-9]*|0) echo "ERROR: LSTAI_REGISTRATION_THREADS must be a positive integer"; exit 1 ;;
esac

load_manifest_input
echo "Processing: ${SUBJ}"
echo "  Site:    ${SITE}"
echo "  Session: ${SESSION}"
echo "  T1w:     ${T1}"
echo "  FLAIR:   ${FLAIR}"
echo "  Method:  LST-AI (T1w + FLAIR, CPU)"
echo "  Registration threads: ${LSTAI_REGISTRATION_THREADS}"

if [ "$(dirname "${T1}")" != "$(dirname "${FLAIR}")" ]; then
    echo "ERROR: LST-AI expects the selected T1w and FLAIR in one staged anat directory."
    exit 1
fi

OUT="${DERIV_DIR}/${SUBJ}/lst_ai"
mkdir -p "${OUT}" "${HDBET_WEIGHTS_DIR}"

# Hash the large container once under a lock; array tasks reuse that hash only
# while the image path, size, and modification time remain unchanged.
sif_sha256=$(cached_sha256_file \
    "${LSTAI_SIF}" "${HDBET_WEIGHTS_DIR}/lst_ai_sif.sha256")
t1_sha256=$(sha256_file "${T1}")
flair_sha256=$(sha256_file "${FLAIR}")
script_sha256=$(sha256_file "${BASH_SOURCE[0]}")
# Lab change 2026-11-10 (validation on validation): greedy's affine registration jitters its samples at random, so repeated
# runs differed; 01_wmh/bin/greedy (first on the container's PATH) adds -jitter 0 to affine calls.
GREEDY_WRAPPER="${PIPE}/01_wmh/bin/greedy"
[ -x "${GREEDY_WRAPPER}" ] || { echo "ERROR: greedy wrapper missing: ${GREEDY_WRAPPER}"; exit 1; }
greedy_wrapper_sha256=$(sha256_file "${GREEDY_WRAPPER}")
METHOD_STAMP="${OUT}/lst_ai_method.txt"
METHOD_ID=$(printf '%s\n' \
    "lst_ai_cache_version=2" \
    "site=${SITE}" "subject=${SUBJ}" "session=${SESSION}" \
    "t1_path=${T1}" "t1_sha256=${t1_sha256}" \
    "flair_path=${FLAIR}" "flair_sha256=${flair_sha256}" \
    "container_path=${LSTAI_SIF}" "container_sha256=${sif_sha256}" \
    "lesion_threshold=${LESION_THRESHOLD}" "device=cpu" \
    "registration_threads=${LSTAI_REGISTRATION_THREADS}" \
    "greedy_affine_jitter=0" "greedy_wrapper_sha256=${greedy_wrapper_sha256}" \
    "script_sha256=${script_sha256}")

if [ -s "${OUT}/wmh_mask.nii.gz" ] && [ -s "${OUT}/wmh_prob.nii.gz" ] \
   && fslhd "${OUT}/wmh_mask.nii.gz" >/dev/null 2>&1 \
   && fslhd "${OUT}/wmh_prob.nii.gz" >/dev/null 2>&1 \
   && [ "$(cat "${METHOD_STAMP}" 2>/dev/null)" = "${METHOD_ID}" ]; then
    echo "  LST-AI outputs and provenance are current; skipping."
    exit 0
fi
rm -f "${METHOD_STAMP}"

RUN_TAG="${SLURM_JOB_ID:-manual}_${SLURM_ARRAY_TASK_ID:-0}_$$"
LST_WORK="${WORK_DIR}/${SUBJ}_lst_ai_${RUN_TAG}"
RAW_OUT="${LST_WORK}/output"
LST_TEMP="${LST_WORK}/temp"
PROB_PARTIAL="${OUT}/.wmh_prob.partial.${RUN_TAG}.nii.gz"
MASK_PARTIAL="${OUT}/.wmh_mask.partial.${RUN_TAG}.nii.gz"
mkdir -p "${RAW_OUT}" "${LST_TEMP}"
completed=false
cleanup_lstai() {
    rm -f -- "${PROB_PARTIAL}" "${MASK_PARTIAL}"
    if [ "${completed}" = true ]; then
        case "${LST_WORK}" in "${WORK_DIR}/"*) rm -rf -- "${LST_WORK}" ;; esac
    else
        echo "  Failed work directory retained for diagnosis: ${LST_WORK}" >&2
    fi
}
trap cleanup_lstai EXIT

ANAT_DIR=$(dirname "${T1}")
# CPU threads of LST-AI (torch, numpy) inside the container: without a limit they use every core of the node.
LSTAI_THREADS=${LSTAI_THREADS:-$(job_threads)}
for v in OMP_NUM_THREADS MKL_NUM_THREADS OPENBLAS_NUM_THREADS NUMEXPR_NUM_THREADS ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS; do
    export "SINGULARITYENV_${v}=${LSTAI_THREADS}" "APPTAINERENV_${v}=${LSTAI_THREADS}"
done
echo "  LST-AI CPU threads: ${LSTAI_THREADS}"
run_lstai() {
    singularity exec \
        --contain \
        --bind "${ANAT_DIR}:/custom_apps/lst_input:ro" \
        --bind "${RAW_OUT}:/custom_apps/lst_output" \
        --bind "${LST_TEMP}:/custom_apps/lst_temp" \
        --bind "${HDBET_WEIGHTS_DIR}:${HOME}/hd-bet_params" \
        --bind "$(dirname "${GREEDY_WRAPPER}"):/opt/lab_bin:ro" \
        --env "PREPEND_PATH=/opt/lab_bin" \
        "${LSTAI_SIF}" \
        lst \
            --t1 "/custom_apps/lst_input/$(basename "${T1}")" \
            --flair "/custom_apps/lst_input/$(basename "${FLAIR}")" \
            --output /custom_apps/lst_output \
            --temp /custom_apps/lst_temp \
            --threshold "${LESION_THRESHOLD}" \
            --probability_map \
            --device cpu \
            --threads "${LSTAI_REGISTRATION_THREADS}"
}

# HD-BET may download model weights on first use. Serializing that first run
# prevents concurrent array tasks from producing the truncated-weight EOF error.
WEIGHTS_READY="${HDBET_WEIGHTS_DIR}/.weights_ready"
if [ ! -f "${WEIGHTS_READY}" ]; then
    exec 9>"${HDBET_WEIGHTS_DIR}/.initialization.lock"
    flock -x 9
    if [ ! -f "${WEIGHTS_READY}" ]; then
        echo "  Initializing and validating shared HD-BET weights under lock..."
        run_lstai
        touch "${WEIGHTS_READY}"
        ran_lstai=true
    else
        ran_lstai=false
    fi
    flock -u 9
    exec 9>&-
    if [ "${ran_lstai}" = false ]; then run_lstai; fi
else
    run_lstai
fi

mapfile -t binary_masks < <(find "${RAW_OUT}" -type f -name 'space-flair_seg-lst.nii.gz' -print)
mapfile -t probability_maps < <(find "${LST_WORK}" -type f -name '*space-FLAIR_seg-lst_prob.nii.gz' -print)
if [ "${#binary_masks[@]}" -ne 1 ]; then
    echo "ERROR: Expected exactly one LST-AI binary mask, found ${#binary_masks[@]}"
    exit 1
fi
if [ "${#probability_maps[@]}" -ne 1 ]; then
    echo "ERROR: Expected exactly one LST-AI probability map, found ${#probability_maps[@]}"
    exit 1
fi

cp -- "${binary_masks[0]}" "${MASK_PARTIAL}"
cp -- "${probability_maps[0]}" "${PROB_PARTIAL}"
fslhd "${MASK_PARTIAL}" >/dev/null
fslhd "${PROB_PARTIAL}" >/dev/null

# Both standardized products must remain on the native FLAIR grid.
for image in "${MASK_PARTIAL}" "${PROB_PARTIAL}"; do
    for dim in dim1 dim2 dim3; do
        if [ "$(fslval "${image}" "${dim}" | tr -d ' ')" \
           != "$(fslval "${FLAIR}" "${dim}" | tr -d ' ')" ]; then
            echo "ERROR: LST-AI output is not on the FLAIR grid (${dim} differs): ${image}"
            exit 1
        fi
    done
done

mv -f "${PROB_PARTIAL}" "${OUT}/wmh_prob.nii.gz"
mv -f "${MASK_PARTIAL}" "${OUT}/wmh_mask.nii.gz"
printf '%s\n' "${METHOD_ID}" > "${METHOD_STAMP}.partial"
mv -f "${METHOD_STAMP}.partial" "${METHOD_STAMP}"

# Preserve LST-AI's internal transforms for provenance only. Step 3 estimates
# and validates its own FSL transform chain for atlas regionalization.
REG_OUT="${DERIV_DIR}/${SUBJ}/registrations"
mkdir -p "${REG_OUT}"
for transform in affine_flair_to_mni.mat affine_t1w_to_mni.mat atlas_warp_field.nii.gz; do
    if [ -s "${LST_TEMP}/${transform}" ]; then
        cp -- "${LST_TEMP}/${transform}" "${REG_OUT}/lstai_${transform}.partial"
        mv -f "${REG_OUT}/lstai_${transform}.partial" "${REG_OUT}/lstai_${transform}"
    fi
done

completed=true
echo "  Probability map: ${OUT}/wmh_prob.nii.gz"
echo "  Binary mask:     ${OUT}/wmh_mask.nii.gz"
echo "  Step 1 complete for ${SUBJ}"

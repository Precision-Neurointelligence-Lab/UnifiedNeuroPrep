#!/bin/bash
# Per-visit regional WMH measurements, using the source PL method and a local
# environment supplied by 01_wmh/session_env.sh.
# ============================================================
# Step 3: WMH volumes and regional statistics
#
#   [1] Registrations
#       - FLAIR -> T1 rigid (6 dof); WMH mask copied to T1 only for QC
#       - wmparc (FreeSurfer conformed space) -> T1
#       - T1 -> MNI nonlinear (FLIRT + FNIRT, affine QC) and its inverse
#       - T1 -> FLAIR (inverse of FLAIR -> T1), used to bring masks to FLAIR
#
#   [2] WMH volumes in FLAIR space -> regional_stats/wmh_summary.csv
#       - counted on LST-AI's own FLAIR mask, never resampled
#       - primary total and periventricular / deep outcomes are unrestricted
#       - explicitly named sensitivity outcomes apply FSL make_bianca_mask
#         (BIANCA / UK Biobank), with the excluded lesion volume quantified
#
#   [3] Lobar WMH, MNI structural atlas (native FLAIR space; primary unmasked plus
#       BIANCA-mask sensitivity; all / PV / deep)
#       - atlas split L/R, ventricle gaps filled with the nearest lobe, mapped
#         MNI -> T1 -> FLAIR in one resampling; helper: scripts/mni_lobar_wmh.py
#
#   [4] FreeSurfer wmparc regions (native FLAIR space; juxtacortical WM only)
#
#   [5] JHU WM labels (native FLAIR space; atlas transformed MNI -> T1 -> FLAIR)
#
#   [6] FreeSurfer-based bullseye WMH (native FLAIR space)
#       - subject-specific lobes x four relative ventricle-to-cortex layers
#       - integrated validation of required FreeSurfer images, annotations and surfaces
#
# Run after LST-AI and FreeSurfer for the selected BIDS visit.
# ============================================================


set -euo pipefail
source "${PIPE:?}/01_wmh/session_env.sh"

# --- Load modules ---
load_freesurfer
load_fsl
export FS_LICENSE="${FS_LICENSE}"

# --- Load the exact configured-session inputs selected during setup ---
load_manifest_input
echo "Processing: ${SUBJ}"
echo "  Site:    ${SITE}"
echo "  Session: ${SESSION}"

# --- Paths ---
LST_OUT="${DERIV_DIR}/${SUBJ}/lst_ai"
FS_OUT="${DERIV_DIR}/${SUBJ}/freesurfer/${SUBJ}"
STATS_OUT="${DERIV_DIR}/${SUBJ}/regional_stats"
REG_OUT="${DERIV_DIR}/${SUBJ}/registrations"
mkdir -p "${STATS_OUT}" "${REG_OUT}"

WMH_MASK="${LST_OUT}/wmh_mask.nii.gz"   # LST-AI binary mask, FLAIR space
WMH_PROB="${LST_OUT}/wmh_prob.nii.gz"   # LST-AI probability map, FLAIR space
WMPARC="${FS_OUT}/mri/wmparc.mgz"
T1_FS="${FS_OUT}/mri/T1.mgz"   # FreeSurfer-processed T1 (conformed space)
T1_BIDS="${T1}"

MNI_REF="${FSLDIR}/data/standard/MNI152_T1_1mm.nii.gz"
MNI_REF_2MM="${FSLDIR}/data/standard/MNI152_T1_2mm.nii.gz"
MNI_BRAIN_2MM="${FSLDIR}/data/standard/MNI152_T1_2mm_brain.nii.gz"
FNIRT_CONFIG="${FSLDIR}/etc/flirtsch/T1_2_MNI152_2mm.cnf"
BIANCA_EXCL="${FSLDIR}/data/standard/bianca/bianca_exclusion_mask.nii.gz"
BIANCA_VENT="${FSLDIR}/data/standard/bianca/HarvardOxford-1mm-latvent-dilated.nii.gz"
if [ -z "${JHU_LABELS_ATLAS}" ]; then
    JHU_LABELS_ATLAS="${FSLDIR}/data/atlases/JHU/JHU-ICBM-labels-1mm.nii.gz"
fi
if [ -z "${JHU_TRACTS_ATLAS}" ]; then
    JHU_TRACTS_ATLAS="${FSLDIR}/data/atlases/JHU/JHU-ICBM-tracts-maxprob-thr25-1mm.nii.gz"
fi
if [ -z "${MNI_LOBAR_ATLAS:-}" ]; then
    MNI_LOBAR_ATLAS="${FSLDIR}/data/atlases/MNI/MNI-maxprob-thr0-1mm.nii.gz"
fi
JHU_XML="${FSLDIR}/data/atlases/JHU-labels.xml"
MNI_LOBAR_XML="${FSLDIR}/data/atlases/MNI.xml"

# --- Prerequisite checks ---
for f in "${WMH_MASK}" "${WMPARC}" "${T1_BIDS}" "${FLAIR}" \
         "${JHU_LABELS_ATLAS}" "${MNI_REF}" "${MNI_REF_2MM}" "${MNI_BRAIN_2MM}" "${FNIRT_CONFIG}" \
         "${BIANCA_EXCL}" "${BIANCA_VENT}" "${JHU_XML}" "${MNI_LOBAR_ATLAS}" "${MNI_LOBAR_XML}"; do
    if [ ! -f "$f" ]; then
        echo "ERROR: Required file missing: $f"
        exit 1
    fi
done
command -v make_bianca_mask >/dev/null || { echo "ERROR: make_bianca_mask (FSL) not found"; exit 1; }

# Bullseye requires complete FreeSurfer anatomy, not only wmparc.mgz. Fully
# parse every required payload before expensive registrations begin so missing,
# empty, and truncated restored files fail this subject early.
BULLSEYE_SCRIPT="${PIPE}/01_wmh/bullseye_wmh.py"
[ -f "${BULLSEYE_SCRIPT}" ] || { echo "ERROR: Bullseye helper missing: ${BULLSEYE_SCRIPT}"; exit 1; }
BULLSEYE_PYTHON=""
for candidate in "${FSLDIR}/bin/fslpython" "${FSLDIR}/bin/python" "$(command -v python3 || true)"; do
    if [ -n "${candidate}" ] && [ -x "${candidate}" ] \
       && "${candidate}" -c "import nibabel, numpy, scipy" >/dev/null 2>&1; then
        BULLSEYE_PYTHON="${candidate}"
        break
    fi
done
[ -n "${BULLSEYE_PYTHON}" ] || { echo "ERROR: no Python with nibabel, numpy, and scipy for bullseye"; exit 1; }
"${BULLSEYE_PYTHON}" "${BULLSEYE_SCRIPT}" preflight --fs-dir "${FS_OUT}"

valid_nifti() {
    [ -s "$1" ] && fslhd "$1" >/dev/null 2>&1
}
valid_fsl_matrix() {
    [ -s "$1" ] && avscale "$1" >/dev/null 2>&1
}

# Cache provenance. Exact input/atlas content hashes prevent an existing file
# from being reused after a run override, source replacement, threshold change,
# software update, or code change. The complete stamp is published only after
# all of Step 3 succeeds.
STEP3_STAMP="${REG_OUT}/step3_method.txt"
t1_sha256=$(sha256_file "${T1_BIDS}")
flair_sha256=$(sha256_file "${FLAIR}")
wmh_sha256=$(sha256_file "${WMH_MASK}")
wmparc_sha256=$(sha256_file "${WMPARC}")
if [ -s "${T1_FS}" ]; then
    t1_fs_sha256=$(sha256_file "${T1_FS}")
else
    t1_fs_sha256="MISSING_USING_WMPARC_GEOMETRY"
fi
if [ -s "${WMH_PROB}" ]; then
    wmh_prob_sha256=$(sha256_file "${WMH_PROB}")
else
    wmh_prob_sha256="MISSING"
fi
jhu_atlas_sha256=$(sha256_file "${JHU_LABELS_ATLAS}")
jhu_xml_sha256=$(sha256_file "${JHU_XML}")
mni_lobar_atlas_sha256=$(sha256_file "${MNI_LOBAR_ATLAS}")
mni_lobar_xml_sha256=$(sha256_file "${MNI_LOBAR_XML}")
fnirt_config_sha256=$(sha256_file "${FNIRT_CONFIG}")
bianca_excl_sha256=$(sha256_file "${BIANCA_EXCL}")
bianca_vent_sha256=$(sha256_file "${BIANCA_VENT}")
mni_ref_sha256=$(sha256_file "${MNI_REF}")
mni_ref_2mm_sha256=$(sha256_file "${MNI_REF_2MM}")
mni_brain_2mm_sha256=$(sha256_file "${MNI_BRAIN_2MM}")
step3_script_sha256=$(sha256_file "${BASH_SOURCE[0]}")
lobar_script_sha256=$(sha256_file "${PIPE}/01_wmh/mni_lobar_wmh.py")
bullseye_script_sha256=$(sha256_file "${BULLSEYE_SCRIPT}")
bullseye_fs_inputs=""
for relative in mri/aseg.mgz mri/ribbon.mgz label/lh.aparc.annot label/rh.aparc.annot \
                surf/lh.white surf/rh.white surf/lh.pial surf/rh.pial; do
    bullseye_fs_inputs+="${relative}:$(sha256_file "${FS_OUT}/${relative}");"
done
fsl_version=$(cat "${FSLDIR}/etc/fslversion" 2>/dev/null || echo unknown)
freesurfer_version=$(recon-all -version 2>/dev/null | head -1 || true)
STEP3_METHOD=$(printf '%s\n' \
    "step3_cache_version=4" \
    "site=${SITE}" "subject=${SUBJ}" "session=${SESSION}" \
    "t1_path=${T1_BIDS}" "t1_sha256=${t1_sha256}" \
    "flair_path=${FLAIR}" "flair_sha256=${flair_sha256}" \
    "wmh_sha256=${wmh_sha256}" "wmh_prob_sha256=${wmh_prob_sha256}" \
    "wmparc_path=${WMPARC}" "wmparc_sha256=${wmparc_sha256}" "t1_fs_sha256=${t1_fs_sha256}" \
    "lesion_threshold=${LESION_THRESHOLD}" "pv_threshold_mm=${PV_THRESHOLD_MM}" \
    "mni_lobar_fill_mm=${MNI_LOBAR_FILL_MM:-20}" \
    "jhu_atlas=${JHU_LABELS_ATLAS}" "jhu_atlas_sha256=${jhu_atlas_sha256}" \
    "jhu_xml_sha256=${jhu_xml_sha256}" \
    "mni_lobar_atlas=${MNI_LOBAR_ATLAS}" "mni_lobar_atlas_sha256=${mni_lobar_atlas_sha256}" \
    "mni_lobar_xml_sha256=${mni_lobar_xml_sha256}" \
    "fnirt_config_sha256=${fnirt_config_sha256}" \
    "bianca_excl_sha256=${bianca_excl_sha256}" "bianca_vent_sha256=${bianca_vent_sha256}" \
    "fsl_version=${fsl_version}" "freesurfer_version=${freesurfer_version}" \
    "step3_script_sha256=${step3_script_sha256}" "lobar_script_sha256=${lobar_script_sha256}" \
    "bullseye_script_sha256=${bullseye_script_sha256}" \
    "bullseye_fs_inputs=${bullseye_fs_inputs}")
if [ "$(cat "${STEP3_STAMP}" 2>/dev/null)" = "${STEP3_METHOD}" ]; then
    FORCE_STEP3=false
    echo "  Step 3 cache provenance matches current inputs and methods."
else
    FORCE_STEP3=true
    echo "  Step 3 cache provenance changed or is absent; regenerating cached products."
fi
# 2026-11-14: the stamp goes while this step works and comes back last (below), so a run cut off here (some intermediate
# images are written in place and only their header is checked) is rebuilt in full next time instead of trusted
rm -f "${STEP3_STAMP}"

# The LST-AI mask must be on the FLAIR grid, since all volumes are counted there
for dim in dim1 dim2 dim3; do
    if [ "$(fslval "${WMH_MASK}" ${dim} | tr -d ' ')" != "$(fslval "${FLAIR}" ${dim} | tr -d ' ')" ]; then
        echo "ERROR: ${WMH_MASK} is not on the FLAIR grid (${dim} differs)"
        exit 1
    fi
done

# tkregister2 --regheader uses the target volume geometry, not its tissue
# contrast. wmparc.mgz shares the FreeSurfer conformed grid with T1.mgz and is
# therefore a valid header target when a minimal fMRIPrep export omits T1.mgz.
if [ -f "${T1_FS}" ]; then
    FS_REG_TARGET="${T1_FS}"
else
    FS_REG_TARGET="${WMPARC}"
    echo "WARNING: ${T1_FS} is missing; using wmparc.mgz as the FreeSurfer conformed-grid target."
fi

# ============================================================
# [1] Registrations
# ============================================================
echo ""
echo "--- [1] Registrations ---"

# Convert wmparc to nifti
WMPARC_NII="${REG_OUT}/wmparc_native.nii.gz"
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${WMPARC_NII}"; then
    mri_convert "${WMPARC}" "${WMPARC_NII}"
fi

# FLAIR → T1 (BIDS native space)
FLAIR2T1_MAT="${REG_OUT}/flair2t1.mat"
T1_TO_FLAIR_MAT="${REG_OUT}/t1_to_flair.mat"
WMH_IN_T1="${REG_OUT}/wmh_mask_T1space.nii.gz"   # retained for registration QC only

FLAIR_IN_T1="${REG_OUT}/flair_in_T1.nii.gz"
if [ "${FORCE_STEP3}" = true ] || ! valid_fsl_matrix "${FLAIR2T1_MAT}"; then
    echo "  Registering FLAIR → T1..."
    flirt \
        -in "${FLAIR}" \
        -ref "${T1_BIDS}" \
        -out "${FLAIR_IN_T1}" \
        -omat "${FLAIR2T1_MAT}" \
        -dof 6 \
        -cost normmi \
        -interp spline
fi

# The matrix may predate the retained anatomical QC image. Recreate the image
# from the existing transform without changing the registration solution.
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${FLAIR_IN_T1}" || [ "${FLAIR2T1_MAT}" -nt "${FLAIR_IN_T1}" ]; then
    echo "  Applying existing FLAIR → T1 transform for anatomical QC..."
    flirt \
        -in "${FLAIR}" \
        -ref "${T1_BIDS}" \
        -out "${FLAIR_IN_T1}" \
        -init "${FLAIR2T1_MAT}" \
        -applyxfm \
        -interp spline
fi

if [ "${FORCE_STEP3}" = true ] || ! valid_fsl_matrix "${T1_TO_FLAIR_MAT}" || [ "${FLAIR2T1_MAT}" -nt "${T1_TO_FLAIR_MAT}" ]; then
    convert_xfm -omat "${T1_TO_FLAIR_MAT}" -inverse "${FLAIR2T1_MAT}"
fi

# WMH mask → T1 only for registration QC (nearest neighbour keeps it binary).
# Regional volumes below are measured on the untouched native-FLAIR mask.
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${WMH_IN_T1}" || [ "${FLAIR2T1_MAT}" -nt "${WMH_IN_T1}" ]; then
    echo "  Transforming WMH mask to T1 space (registration QC only)..."
    flirt \
        -in "${WMH_MASK}" \
        -ref "${T1_BIDS}" \
        -out "${WMH_IN_T1}" \
        -init "${FLAIR2T1_MAT}" \
        -applyxfm \
        -interp nearestneighbour
fi

# wmparc is in FreeSurfer conformed space — bring it to T1 BIDS space
WMPARC_IN_T1BIDS="${REG_OUT}/wmparc_in_T1bids.nii.gz"
FS_TO_T1_MAT="${REG_OUT}/fst1_to_t1bids.mat"

if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${WMPARC_IN_T1BIDS}" || ! valid_fsl_matrix "${FS_TO_T1_MAT}"; then
    echo "  Aligning wmparc → T1 BIDS space..."
    # Derive the FreeSurfer-conformed ↔ BIDS-T1 header transform.
    tkregister2 \
        --mov "${T1_BIDS}" \
        --targ "${FS_REG_TARGET}" \
        --reg "${REG_OUT}/t1bids_to_fst1.dat" \
        --fslregout "${REG_OUT}/t1bids_to_fst1.mat" \
        --regheader \
        --noedit

    # Invert: FS conformed → T1 BIDS
    convert_xfm \
        -omat "${FS_TO_T1_MAT}" \
        -inverse "${REG_OUT}/t1bids_to_fst1.mat"

    # Apply to wmparc
    flirt \
        -in "${WMPARC_NII}" \
        -ref "${T1_BIDS}" \
        -out "${WMPARC_IN_T1BIDS}" \
        -init "${FS_TO_T1_MAT}" \
        -applyxfm \
        -interp nearestneighbour
fi

# Apply the complete FreeSurfer-conformed -> T1 -> FLAIR affine chain once to
# the discrete wmparc labels. Regional WMH is then counted without resampling
# the native-FLAIR lesion mask.
FS_TO_FLAIR_MAT="${REG_OUT}/fst1_to_flair.mat"
WMPARC_IN_FLAIR="${REG_OUT}/wmparc_FLAIRspace.nii.gz"
if [ "${FORCE_STEP3}" = true ] || ! valid_fsl_matrix "${FS_TO_FLAIR_MAT}" \
   || [ "${FS_TO_T1_MAT}" -nt "${FS_TO_FLAIR_MAT}" ] || [ "${T1_TO_FLAIR_MAT}" -nt "${FS_TO_FLAIR_MAT}" ]; then
    convert_xfm -omat "${FS_TO_FLAIR_MAT}" -concat "${T1_TO_FLAIR_MAT}" "${FS_TO_T1_MAT}"
fi
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${WMPARC_IN_FLAIR}" \
   || [ "${WMPARC_NII}" -nt "${WMPARC_IN_FLAIR}" ] || [ "${FS_TO_FLAIR_MAT}" -nt "${WMPARC_IN_FLAIR}" ]; then
    echo "  Transforming wmparc directly to native FLAIR space..."
    flirt -in "${WMPARC_NII}" -ref "${FLAIR}" -out "${WMPARC_IN_FLAIR}" \
        -init "${FS_TO_FLAIR_MAT}" -applyxfm -interp nearestneighbour
fi

# T1 → MNI. Physical WMH volumes are always measured in subject space; MNI
# atlases (JHU, BIANCA exclusion mask, MNI lobes) are warped to the T1.
T1_BRAIN="${REG_OUT}/t1_bids_brain.nii.gz"
T1_BRAINMASK="${REG_OUT}/t1_bids_brainmask_from_wmparc.nii.gz"
T1_TO_MNI_AFF="${REG_OUT}/t1_to_mni_affine.mat"
T1_AFFINE_MNI="${REG_OUT}/t1_affine_mni_2mm.nii.gz"
T1_TO_MNI_WARP="${REG_OUT}/t1_to_mni_warp.nii.gz"
MNI_TO_T1_WARP="${REG_OUT}/mni_to_t1_warp.nii.gz"
T1_IN_MNI="${REG_OUT}/t1_in_mni_1mm.nii.gz"
JHU_IN_T1="${REG_OUT}/jhu_labels_T1space.nii.gz"
WMH_IN_MNI="${REG_OUT}/wmh_mask_MNI.nii.gz"

# Registration method v3. v1 (BET -R -f 0.3 + FLIRT with its default +/-90 deg
# search) produced rotated/flipped affines in some visits (diagonal near 0
# or negative), which then misplaced JHU and MNI-lobar labels. v2 introduced the
# wmparc brain mask and constrained search; v3 adds exact input/software/standard
# image provenance to that same registration method. It skull-strips
# with the FreeSurfer brain mask (wmparc), limits the FLIRT rotation search, and
# checks the affine before anything uses it. Outputs made with another method are
# removed so everything downstream is recomputed (lobar stats in [3] re-run
# because the warp becomes newer).
REG_STAMP="${REG_OUT}/mni_reg_method.txt"
REG_METHOD=$(printf '%s\n' \
    "t1_mni_reg=v3" "brainmask=wmparc" "flirt_search=30deg" "affine_qc=1" \
    "t1_sha256=${t1_sha256}" "wmparc_sha256=${wmparc_sha256}" "t1_fs_sha256=${t1_fs_sha256}" \
    "fsl_version=${fsl_version}" "fnirt_config_sha256=${fnirt_config_sha256}" \
    "mni_ref_sha256=${mni_ref_sha256}" "mni_ref_2mm_sha256=${mni_ref_2mm_sha256}" \
    "mni_brain_2mm_sha256=${mni_brain_2mm_sha256}")
if [ "$(cat "${REG_STAMP}" 2>/dev/null)" != "${REG_METHOD}" ]; then
    echo "  MNI registration method changed (or first run): recomputing T1 → MNI registration"
    rm -f "${REG_STAMP}" "${T1_BRAIN}" "${T1_BRAINMASK}" "${T1_TO_MNI_AFF}" "${T1_AFFINE_MNI}" \
          "${T1_TO_MNI_WARP}" "${MNI_TO_T1_WARP}" "${T1_IN_MNI}" "${REG_OUT}/t1_in_mni_2mm.nii.gz" \
          "${JHU_IN_T1}" "${WMH_IN_MNI}"
fi

# Skull-strip with the FreeSurfer brain (all wmparc labels, dilated, holes filled).
# The brain-extracted T1 is used for the affine and FAST; FNIRT receives the
# full-head T1, as expected by FSL's standard T1 config.
if ! valid_nifti "${T1_BRAIN}"; then
    echo "  Skull-stripping the BIDS T1 with the FreeSurfer (wmparc) brain mask..."
    fslmaths "${WMPARC_IN_T1BIDS}" -bin -kernel sphere 3 -dilM -fillh "${T1_BRAINMASK}"
    fslmaths "${T1_BIDS}" -mas "${T1_BRAINMASK}" "${T1_BRAIN}"
fi

if ! valid_fsl_matrix "${T1_TO_MNI_AFF}"; then
    echo "  Computing affine T1 → MNI initialization (rotation search limited to ±30°)..."
    flirt \
        -in "${T1_BRAIN}" \
        -ref "${MNI_BRAIN_2MM}" \
        -out "${T1_AFFINE_MNI}" \
        -omat "${T1_TO_MNI_AFF}" \
        -dof 12 \
        -cost corratio \
        -searchrx -30 30 -searchry -30 30 -searchrz -30 30
fi

# Affine QC: decompose the 3x3 part into its closest rotation (polar decomposition)
# and scales (singular values). Plausible = no reflection, rotation <= 45 deg (head
# tilt of 20-30 deg in the scanner is common) and scales 0.7-1.6. Catches the
# 90-180 deg rotated / flipped solutions of method v1; such an affine stops the job
# instead of silently feeding atlas stats.
QC_PYTHON=""
for candidate in "${FSLDIR}/bin/fslpython" "${FSLDIR}/bin/python" "$(command -v python3 || true)"; do
    if [ -n "${candidate}" ] && [ -x "${candidate}" ] && "${candidate}" -c "import numpy" >/dev/null 2>&1; then
        QC_PYTHON="${candidate}"; break
    fi
done
[ -n "${QC_PYTHON}" ] || { echo "ERROR: no python with numpy for the affine QC"; exit 1; }
if ! "${QC_PYTHON}" - "${T1_TO_MNI_AFF}" <<'PYQC'
import sys, numpy as np
A = np.loadtxt(sys.argv[1])[:3, :3]
U, S, Vt = np.linalg.svd(A)
R = U @ Vt
reflection = np.linalg.det(R) < 0
angle = np.degrees(np.arccos(np.clip((np.trace(R) - 1) / 2, -1, 1)))
ok = (not reflection) and angle <= 45 and S.min() >= 0.7 and S.max() <= 1.6
print(f'  Affine QC: rotation = {angle:.1f} deg, scales = {S[0]:.2f} {S[1]:.2f} {S[2]:.2f}, '
      f'det = {np.linalg.det(A):.2f}, reflection = {reflection} -> {"OK" if ok else "FAIL"}')
sys.exit(0 if ok else 1)
PYQC
then
    echo "ERROR: implausible T1 → MNI affine for ${SUBJ} (see matrix below); not using it."
    cat "${T1_TO_MNI_AFF}"
    mv -f "${T1_TO_MNI_AFF}" "${T1_TO_MNI_AFF%.mat}_FAILED.mat"
    exit 1
fi
rm -f "${T1_TO_MNI_AFF%.mat}_FAILED.mat"   # stale rejection from an earlier QC version

if ! valid_nifti "${T1_TO_MNI_WARP}"; then
    echo "  Computing nonlinear T1 → MNI warp with FNIRT..."
    fnirt \
        --in="${T1_BIDS}" \
        --ref="${MNI_REF_2MM}" \
        --aff="${T1_TO_MNI_AFF}" \
        --config="${FNIRT_CONFIG}" \
        --cout="${T1_TO_MNI_WARP}" \
        --iout="${REG_OUT}/t1_in_mni_2mm.nii.gz"
fi

if ! valid_nifti "${MNI_TO_T1_WARP}" || [ "${T1_TO_MNI_WARP}" -nt "${MNI_TO_T1_WARP}" ]; then
    echo "  Inverting nonlinear warp for MNI atlas → T1..."
    invwarp \
        --warp="${T1_TO_MNI_WARP}" \
        --ref="${T1_BIDS}" \
        --out="${MNI_TO_T1_WARP}"
fi

# Retain forward-warped anatomical and WMH images for registration QC. Apply
# FLAIR → T1 (premat) and T1 → MNI (warp) to the original WMH mask in a
# single resampling operation.
if ! valid_nifti "${T1_IN_MNI}" || [ "${T1_TO_MNI_WARP}" -nt "${T1_IN_MNI}" ]; then
    applywarp \
        --in="${T1_BIDS}" \
        --ref="${MNI_REF}" \
        --warp="${T1_TO_MNI_WARP}" \
        --out="${T1_IN_MNI}" \
        --interp=spline
fi

if ! valid_nifti "${WMH_IN_MNI}" || [ "${T1_TO_MNI_WARP}" -nt "${WMH_IN_MNI}" ] \
   || [ "${FLAIR2T1_MAT}" -nt "${WMH_IN_MNI}" ]; then
    echo "  Transforming WMH mask FLAIR → T1 → MNI for QC..."
    applywarp \
        --in="${WMH_MASK}" \
        --ref="${MNI_REF}" \
        --premat="${FLAIR2T1_MAT}" \
        --warp="${T1_TO_MNI_WARP}" \
        --out="${WMH_IN_MNI}" \
        --interp=nn
fi

# All MNI registration products now come from the current method.
echo "${REG_METHOD}" > "${REG_STAMP}"

# ============================================================
# [2] WMH volumes in FLAIR space
#   - every volume is counted on LST-AI's FLAIR mask, so the lesions are never
#     resampled; the anatomical masks are built in T1 space and moved
#     T1 -> FLAIR (trilinear, thresholded at 0.5)
#   - periventricular = within PV_THRESHOLD_MM of the FreeSurfer lateral
#     ventricles, deep = the rest; PV + deep = total (checked)
#   - optional sensitivity constraint: FSL make_bianca_mask (Griffanti et al.
#     2016, UK Biobank). It removes common false-positive locations but can also
#     remove genuine juxtacortical or atypical lesions; it never defines the
#     primary total/PV/deep or primary lobar outcomes
# ============================================================
echo ""
echo "--- [2] WMH volumes (FLAIR space) ---"

VENT_MASK="${REG_OUT}/ventricles_T1bids.nii.gz"
VENT_DIST="${REG_OUT}/ventricle_distmap.nii.gz"
PV_THRESHOLD_TAG="${PV_THRESHOLD_MM//./p}"
PV_MASK="${REG_OUT}/pv_zone_${PV_THRESHOLD_TAG}mm_all_wmh_mask.nii.gz"
FAST_BASE="${REG_OUT}/t1_bids_fast"
FAST_CSF="${FAST_BASE}_pve_0.nii.gz"
WM_MASK="${REG_OUT}/t1_bids_bianca_mask.nii.gz"      # written by make_bianca_mask
WM_IN_FLAIR="${REG_OUT}/wm_mask_bianca_FLAIRspace.nii.gz"
PV_IN_FLAIR="${REG_OUT}/pv_zone_${PV_THRESHOLD_TAG}mm_FLAIRspace.nii.gz"
VENT_IN_FLAIR="${REG_OUT}/ventricles_FLAIRspace.nii.gz"

if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${VENT_MASK}"; then
    echo "  Extracting ventricle labels from wmparc (4=L-Lat-Vent, 43=R-Lat-Vent, 5=L-Inf-Lat-Vent, 44=R-Inf-Lat-Vent)..."
    fslmaths "${WMPARC_IN_T1BIDS}" -thr 4  -uthr 4  -bin "${WORK_DIR}/${SUBJ}_lvent.nii.gz"
    fslmaths "${WMPARC_IN_T1BIDS}" -thr 43 -uthr 43 -bin "${WORK_DIR}/${SUBJ}_rvent.nii.gz"
    fslmaths "${WMPARC_IN_T1BIDS}" -thr 5  -uthr 5  -bin "${WORK_DIR}/${SUBJ}_livent.nii.gz"
    fslmaths "${WMPARC_IN_T1BIDS}" -thr 44 -uthr 44 -bin "${WORK_DIR}/${SUBJ}_rivent.nii.gz"
    fslmaths "${WORK_DIR}/${SUBJ}_lvent.nii.gz" \
        -add "${WORK_DIR}/${SUBJ}_rvent.nii.gz" \
        -add "${WORK_DIR}/${SUBJ}_livent.nii.gz" \
        -add "${WORK_DIR}/${SUBJ}_rivent.nii.gz" \
        -bin "${VENT_MASK}"
    rm -f "${WORK_DIR}/${SUBJ}_lvent.nii.gz" "${WORK_DIR}/${SUBJ}_rvent.nii.gz" \
          "${WORK_DIR}/${SUBJ}_livent.nii.gz" "${WORK_DIR}/${SUBJ}_rivent.nii.gz"
fi

if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${VENT_DIST}"; then
    echo "  Computing distance map from ventricle surface..."
    distancemap -i "${VENT_MASK}" -o "${VENT_DIST}"
fi

if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${PV_MASK}"; then
    echo "  Defining periventricular zone (<= ${PV_THRESHOLD_MM}mm)..."
    # distancemap is zero inside the source mask; add the ventricles back so
    # any WMH/ventricle overlap is classified and separately flagged.
    fslmaths "${VENT_DIST}" -uthr "${PV_THRESHOLD_MM}" -bin \
        -add "${VENT_MASK}" -bin "${PV_MASK}"
fi

if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${FAST_CSF}" || [ "${T1_BRAIN}" -nt "${FAST_CSF}" ]; then
    echo "  FAST tissue segmentation of the T1 brain (CSF map for the WM mask)..."
    fast -t 1 -n 3 -o "${FAST_BASE}" "${T1_BRAIN}"
fi

if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${WM_MASK}" || [ "${FAST_CSF}" -nt "${WM_MASK}" ] || [ "${MNI_TO_T1_WARP}" -nt "${WM_MASK}" ]; then
    echo "  Building the white-matter mask with make_bianca_mask..."
    # make_bianca_mask reads <base>_brain.nii.gz and reuses <base>_brain_mask.nii.gz
    # if present; remove it so it is always rebuilt from the current T1 brain.
    rm -f "${REG_OUT}/t1_bids_brain_mask.nii.gz"
    make_bianca_mask "${REG_OUT}/t1_bids" "${FAST_CSF}" "${MNI_TO_T1_WARP}"
    [ -f "${WM_MASK}" ] || { echo "ERROR: make_bianca_mask did not write ${WM_MASK}"; exit 1; }
fi

to_flair_mask() {   # $1 = binary mask in T1 BIDS space, $2 = output mask in FLAIR space
    flirt -in "$1" -ref "${FLAIR}" -applyxfm -init "${T1_TO_FLAIR_MAT}" -interp trilinear -out "$2"
    fslmaths "$2" -thr 0.5 -bin "$2"
}
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${WM_IN_FLAIR}" || [ "${WM_MASK}" -nt "${WM_IN_FLAIR}" ] || [ "${T1_TO_FLAIR_MAT}" -nt "${WM_IN_FLAIR}" ]; then
    echo "  WM mask -> FLAIR space..."
    to_flair_mask "${WM_MASK}" "${WM_IN_FLAIR}"
fi
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${PV_IN_FLAIR}" || [ "${PV_MASK}" -nt "${PV_IN_FLAIR}" ] || [ "${T1_TO_FLAIR_MAT}" -nt "${PV_IN_FLAIR}" ]; then
    echo "  Periventricular zone -> FLAIR space..."
    to_flair_mask "${PV_MASK}" "${PV_IN_FLAIR}"
fi
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${VENT_IN_FLAIR}" || [ "${VENT_MASK}" -nt "${VENT_IN_FLAIR}" ] || [ "${T1_TO_FLAIR_MAT}" -nt "${VENT_IN_FLAIR}" ]; then
    echo "  Ventricles -> FLAIR space..."
    to_flair_mask "${VENT_MASK}" "${VENT_IN_FLAIR}"
fi

# Persistent secondary lesion mask on the same native FLAIR grid as the
# unmodified LST-AI output. This exact image is used by both the summary and
# the BIANCA-masked lobar sensitivity analysis.
WMH_WM_IN_FLAIR="${REG_OUT}/wmh_mask_bianca_FLAIRspace.nii.gz"
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${WMH_WM_IN_FLAIR}" \
   || [ "${WMH_MASK}" -nt "${WMH_WM_IN_FLAIR}" ] || [ "${WM_IN_FLAIR}" -nt "${WMH_WM_IN_FLAIR}" ]; then
    echo "  Building BIANCA-masked WMH on the native FLAIR grid..."
    fslmaths "${WMH_MASK}" -bin -mas "${WM_IN_FLAIR}" "${WMH_WM_IN_FLAIR}"
fi

TMP="${WORK_DIR}/${SUBJ}_flairvol"
fslmaths "${WMH_MASK}" -bin "${TMP}_all.nii.gz"
fslmaths "${TMP}_all.nii.gz" -mas "${PV_IN_FLAIR}" "${TMP}_pv.nii.gz"
fslmaths "${TMP}_all.nii.gz" -sub "${TMP}_pv.nii.gz" -bin "${TMP}_deep.nii.gz"
fslmaths "${WMH_WM_IN_FLAIR}" -bin "${TMP}_wm.nii.gz"
fslmaths "${TMP}_wm.nii.gz" -mas "${PV_IN_FLAIR}" "${TMP}_wmpv.nii.gz"
fslmaths "${TMP}_wm.nii.gz" -sub "${TMP}_wmpv.nii.gz" -bin "${TMP}_wmdeep.nii.gz"
fslmaths "${TMP}_all.nii.gz" -mas "${VENT_IN_FLAIR}" "${TMP}_vent.nii.gz"

read -r total_vox total_mm3   <<< "$(fslstats "${TMP}_all.nii.gz" -V)"
read -r pv_vox pv_mm3         <<< "$(fslstats "${TMP}_pv.nii.gz" -V)"
read -r deep_vox deep_mm3     <<< "$(fslstats "${TMP}_deep.nii.gz" -V)"
read -r wm_vox wm_mm3         <<< "$(fslstats "${TMP}_wm.nii.gz" -V)"
read -r wmpv_vox wmpv_mm3     <<< "$(fslstats "${TMP}_wmpv.nii.gz" -V)"
read -r wmdeep_vox wmdeep_mm3 <<< "$(fslstats "${TMP}_wmdeep.nii.gz" -V)"
read -r vent_vox vent_mm3     <<< "$(fslstats "${TMP}_vent.nii.gz" -V)"
# Mean LST-AI lesion probability inside the binary WMH mask
if [ -f "${WMH_PROB}" ] && [ "${total_vox}" -gt 0 ]; then
    mean_prob=$(fslstats "${WMH_PROB}" -k "${TMP}_all.nii.gz" -M | tr -d ' ')
else
    mean_prob="NA"
fi
rm -f "${TMP}"_*.nii.gz

bianca_excluded_mm3=$(awk -v a="${total_mm3}" -v b="${wm_mm3}" 'BEGIN {printf "%.6f", a - b}')
if awk -v t="${total_mm3}" 'BEGIN { exit !(t > 0) }'; then
    bianca_excluded_pct=$(awk -v e="${bianca_excluded_mm3}" -v t="${total_mm3}" \
        'BEGIN {printf "%.6f", 100 * e / t}')
else
    bianca_excluded_pct="NA"
fi
flair_vox_mm3=$(awk -v a="$(fslval "${FLAIR}" pixdim1)" -v b="$(fslval "${FLAIR}" pixdim2)" -v c="$(fslval "${FLAIR}" pixdim3)" \
    'BEGIN {printf "%.6f", a * b * c}')

if [ $((pv_vox + deep_vox)) -ne "${total_vox}" ] || [ $((wmpv_vox + wmdeep_vox)) -ne "${wm_vox}" ]; then
    echo "ERROR: PV + deep does not add up to the total (all: ${pv_vox}+${deep_vox} vs ${total_vox};" \
         "white matter: ${wmpv_vox}+${wmdeep_vox} vs ${wm_vox} voxels)"
    exit 1
fi

# Stats files are written to *.partial and renamed only when complete, so a job
# killed mid-way (e.g. time limit) never leaves a truncated file for 04_aggregate.
SUMMARY="${STATS_OUT}/wmh_summary.csv"
echo "subject,space,flair_voxel_mm3,pv_threshold_mm,secondary_mask,total_wmh_voxels,total_wmh_mm3,pv_wmh_mm3,deep_wmh_mm3,bianca_masked_wmh_mm3,bianca_masked_pv_wmh_mm3,bianca_masked_deep_wmh_mm3,bianca_excluded_wmh_mm3,bianca_excluded_wmh_percent,wmh_inside_ventricles_mm3,mean_lesion_prob" \
    > "${SUMMARY}.partial"
echo "${SUBJ},FLAIR,${flair_vox_mm3},${PV_THRESHOLD_MM},bianca_exclusion,${total_vox},${total_mm3},${pv_mm3},${deep_mm3},${wm_mm3},${wmpv_mm3},${wmdeep_mm3},${bianca_excluded_mm3},${bianca_excluded_pct},${vent_mm3},${mean_prob}" \
    >> "${SUMMARY}.partial"
mv -f "${SUMMARY}.partial" "${SUMMARY}"

echo "  WMH summary: ${SUMMARY}"
echo "  Total WMH:           ${total_mm3} mm³ (${total_vox} FLAIR voxels of ${flair_vox_mm3} mm³); PV ${pv_mm3}, deep ${deep_mm3}"
echo "  BIANCA-masked sensitivity outcome: ${wm_mm3} mm³; PV ${wmpv_mm3}, deep ${wmdeep_mm3}"
echo "  QC: ${bianca_excluded_mm3} mm³ (${bianca_excluded_pct}%) removed by the BIANCA mask; ${vent_mm3} mm³ inside ventricles"

# ============================================================
# [3] Lobar WMH with the MNI structural atlas (native FLAIR space)
#   The MNI structural atlas (FSL data/atlases/MNI, max-probability thr0)
#   labels frontal, parietal, temporal, occipital and insula including the
#   underlying white matter, plus caudate, putamen, thalamus and cerebellum.
#   - split into left / right at the MNI midline (x < 0 = left)
#   - atlas gaps (ventricles and surroundings) inside the MNI brain mask are
#     filled with the nearest lobe label of the same hemisphere (<= fill mm;
#     brainstem excluded), so periventricular WMH is not left unlabeled
#   - transformed MNI -> T1 -> native FLAIR in one applywarp call using the
#     inverse FNIRT warp plus T1 -> FLAIR post-matrix (nearest neighbour)
#   - the native LST-AI lesion mask is never resampled
#   - primary: all WMH, without the optional BIANCA false-positive exclusion
#   - sensitivity: the same counts after applying the BIANCA exclusion mask
#   - both are counted per region overall and split into periventricular / deep
#   - every WMH voxel is counted once (region or `unlabeled`); job fails otherwise
#   - stdout reports % of WMH placed via the gap fill and % outside the
#     filled atlas; a large outside share means a registration or
#     segmentation failure for that subject
#   (FreeSurfer wmparc parcels in [4] only cover WM within ~5 mm of cortex;
#    the MNI structural atlas here remains the primary lobar framework.)
# ============================================================
echo ""
echo "--- [3] Lobar WMH, native FLAIR space (primary unmasked + BIANCA sensitivity) ---"

if [ -z "${MNI_LOBAR_ATLAS:-}" ]; then
    MNI_LOBAR_ATLAS="${FSLDIR}/data/atlases/MNI/MNI-maxprob-thr0-1mm.nii.gz"
fi
MNI_BRAIN_MASK="${FSLDIR}/data/standard/MNI152_T1_1mm_brain_mask.nii.gz"
HO_SUB_ATLAS="${FSLDIR}/data/atlases/HarvardOxford/HarvardOxford-sub-maxprob-thr0-1mm.nii.gz"
HO_SUB_XML="${FSLDIR}/data/atlases/HarvardOxford-Subcortical.xml"
FILL_MM="${MNI_LOBAR_FILL_MM:-20}"

ATLAS_LR_MNI="${WORK_DIR}/${SUBJ}_mni_lobar_LR.nii.gz"
ATLAS_NAMES="${REG_OUT}/mni_lobar_names.tsv"
ATLAS_IN_FLAIR="${REG_OUT}/mni_lobar_LR_FLAIRspace.nii.gz"
MNI_LOBAR_STATS="${STATS_OUT}/wmh_mni_lobar_stats.csv"
MNI_LOBAR_BIANCA_STATS="${STATS_OUT}/wmh_mni_lobar_bianca_masked_stats.csv"
LOBAR_STAMP="${REG_OUT}/mni_lobar_method.txt"
LOBAR_METHOD="atlas=$(basename "${MNI_LOBAR_ATLAS}") space=FLAIR transform=mni2t1warp_plus_t12flair_postmat gapfill_mm=${FILL_MM} primary_mask=none secondary_mask=bianca_exclusion version=5"

for f in "${MNI_LOBAR_ATLAS}" "${MNI_LOBAR_XML}" "${MNI_BRAIN_MASK}" "${HO_SUB_ATLAS}" "${HO_SUB_XML}" \
         "${PIPE}/01_wmh/mni_lobar_wmh.py"; do
    if [ ! -f "$f" ]; then
        echo "ERROR: Required lobar atlas file missing: $f"
        exit 1
    fi
done

# Re-run whenever an input is newer than the output or the method changed,
# so stale lobar stats are never kept.
if [ "${FORCE_STEP3}" = false ] && [ -f "${MNI_LOBAR_STATS}" ] && [ -f "${MNI_LOBAR_BIANCA_STATS}" ] && [ -f "${ATLAS_IN_FLAIR}" ] \
   && [ "$(cat "${LOBAR_STAMP}" 2>/dev/null)" = "${LOBAR_METHOD}" ] \
   && [ "${MNI_LOBAR_STATS}" -nt "${MNI_TO_T1_WARP}" ] \
   && [ "${MNI_LOBAR_STATS}" -nt "${T1_TO_FLAIR_MAT}" ] \
   && [ "${MNI_LOBAR_STATS}" -nt "${WMH_MASK}" ] \
   && [ "${MNI_LOBAR_STATS}" -nt "${PV_IN_FLAIR}" ] \
   && [ "${MNI_LOBAR_BIANCA_STATS}" -nt "${WMH_WM_IN_FLAIR}" ] \
   && [ "${MNI_LOBAR_BIANCA_STATS}" -nt "${PV_IN_FLAIR}" ]; then
    echo "  Primary and BIANCA-masked lobar stats up to date, skipping."
else
    # Python with nibabel + scipy: prefer FSL's bundled interpreter
    LOBAR_PYTHON=""
    for candidate in "${FSLDIR}/bin/fslpython" "${FSLDIR}/bin/python" "$(command -v python3 || true)"; do
        if [ -n "${candidate}" ] && [ -x "${candidate}" ] \
           && "${candidate}" -c "import nibabel, scipy" >/dev/null 2>&1; then
            LOBAR_PYTHON="${candidate}"
            break
        fi
    done
    [ -n "${LOBAR_PYTHON}" ] || { echo "ERROR: No python with nibabel and scipy found (checked FSL's python and python3)."; exit 1; }

    echo "  Atlas: ${MNI_LOBAR_ATLAS}"
    echo "  Splitting atlas into left / right and filling gaps (nearest lobe, <= ${FILL_MM} mm)..."
    rm -f "${LOBAR_STAMP}"
    "${LOBAR_PYTHON}" "${PIPE}/01_wmh/mni_lobar_wmh.py" split \
        --atlas "${MNI_LOBAR_ATLAS}" \
        --xml "${MNI_LOBAR_XML}" \
        --brain-mask "${MNI_BRAIN_MASK}" \
        --brainstem-atlas "${HO_SUB_ATLAS}" \
        --brainstem-xml "${HO_SUB_XML}" \
        --fill-mm "${FILL_MM}" \
        --out "${ATLAS_LR_MNI}" \
        --out-names "${ATLAS_NAMES}"

    echo "  Transforming atlas MNI → T1 → native FLAIR in one resampling operation..."
    applywarp \
        --in="${ATLAS_LR_MNI}" \
        --ref="${FLAIR}" \
        --warp="${MNI_TO_T1_WARP}" \
        --postmat="${T1_TO_FLAIR_MAT}" \
        --out="${ATLAS_IN_FLAIR}" \
        --interp=nn
    rm -f "${ATLAS_LR_MNI}"

    echo "  Counting primary unmasked WMH per region (all / periventricular / deep)..."
    "${LOBAR_PYTHON}" "${PIPE}/01_wmh/mni_lobar_wmh.py" count \
        --labels "${ATLAS_IN_FLAIR}" \
        --names "${ATLAS_NAMES}" \
        --wmh "${WMH_MASK}" \
        --pv-mask "${PV_IN_FLAIR}" \
        --out-csv "${MNI_LOBAR_STATS}"

    echo "  Counting BIANCA-masked sensitivity WMH per region..."
    "${LOBAR_PYTHON}" "${PIPE}/01_wmh/mni_lobar_wmh.py" count \
        --labels "${ATLAS_IN_FLAIR}" \
        --names "${ATLAS_NAMES}" \
        --wmh "${WMH_WM_IN_FLAIR}" \
        --pv-mask "${PV_IN_FLAIR}" \
        --out-csv "${MNI_LOBAR_BIANCA_STATS}"
    echo "${LOBAR_METHOD}" > "${LOBAR_STAMP}"

    echo "  Atlas in native FLAIR space: ${ATLAS_IN_FLAIR}"
    echo "  Primary lobar stats:          ${MNI_LOBAR_STATS}"
    echo "  BIANCA sensitivity lobar stats: ${MNI_LOBAR_BIANCA_STATS}"
fi

# ============================================================
# [4] WMH in FreeSurfer wmparc regions (native FLAIR space;
#     juxtacortical WM only)
# ============================================================
echo ""
echo "--- [4] wmparc regional WMH (native FLAIR space) ---"

# wmparc label IDs 3001-3035 = left WM parcels, 4001-4035 = right WM parcels
echo "  Running mri_segstats on wmparc..."
WMPARC_STATS="${STATS_OUT}/wmh_wmparc_stats.txt"
WMPARC_AVGWF="${STATS_OUT}/wmh_wmparc_avgwf.txt"
WMPARC_SFAVG="${STATS_OUT}/wmh_wmparc_sfavg.txt"
WMPARC_STAMP="${REG_OUT}/wmparc_stats_method.txt"
WMPARC_METHOD="space=FLAIR transform=freesurfer2t1_plus_t12flair_concat interpolation=nearestneighbour version=3"
mri_segstats \
    --seg "${WMPARC_IN_FLAIR}" \
    --in "${WMH_MASK}" \
    --sum "${WMPARC_STATS}.partial" \
    --ctab "${FREESURFER_HOME}/WMParcStatsLUT.txt" \
    --excludeid 0 \
    --avgwf "${WMPARC_AVGWF}.partial" \
    --sfavg "${WMPARC_SFAVG}.partial"
mv -f "${WMPARC_STATS}.partial" "${WMPARC_STATS}"
mv -f "${WMPARC_AVGWF}.partial" "${WMPARC_AVGWF}"
mv -f "${WMPARC_SFAVG}.partial" "${WMPARC_SFAVG}"
printf '%s\n' "${WMPARC_METHOD}" > "${WMPARC_STAMP}.partial"
mv -f "${WMPARC_STAMP}.partial" "${WMPARC_STAMP}"

echo "  wmparc stats: ${WMPARC_STATS}"

# ============================================================
# [5] WMH in JHU WM Atlas (native FLAIR space)
#   The discrete JHU atlas is transformed MNI -> T1 -> FLAIR in one applywarp
#   call. The T1-space label image is retained only for registration QC.
# ============================================================
echo ""
echo "--- [5] JHU atlas-based regional WMH (native FLAIR space) ---"

# Retain the MNI -> T1 label image for visual validation of the nonlinear warp.
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${JHU_IN_T1}" || [ "${MNI_TO_T1_WARP}" -nt "${JHU_IN_T1}" ] \
   || [ "${JHU_LABELS_ATLAS}" -nt "${JHU_IN_T1}" ]; then
    echo "  Transforming JHU labels from MNI → native T1 space..."
    applywarp \
        --in="${JHU_LABELS_ATLAS}" \
        --ref="${T1_BIDS}" \
        --warp="${MNI_TO_T1_WARP}" \
        --out="${JHU_IN_T1}" \
        --interp=nn
fi

# Apply the nonlinear MNI -> T1 warp and rigid T1 -> FLAIR matrix in one
# nearest-neighbour resampling, following FSL's warp + postmat convention.
JHU_IN_FLAIR="${REG_OUT}/jhu_labels_FLAIRspace.nii.gz"
if [ "${FORCE_STEP3}" = true ] || ! valid_nifti "${JHU_IN_FLAIR}" \
   || [ "${MNI_TO_T1_WARP}" -nt "${JHU_IN_FLAIR}" ] \
   || [ "${T1_TO_FLAIR_MAT}" -nt "${JHU_IN_FLAIR}" ] \
   || [ "${JHU_LABELS_ATLAS}" -nt "${JHU_IN_FLAIR}" ]; then
    echo "  Transforming JHU labels MNI → T1 → native FLAIR in one resampling operation..."
    applywarp \
        --in="${JHU_LABELS_ATLAS}" \
        --ref="${FLAIR}" \
        --warp="${MNI_TO_T1_WARP}" \
        --postmat="${T1_TO_FLAIR_MAT}" \
        --out="${JHU_IN_FLAIR}" \
        --interp=nn
fi

echo "  Extracting JHU regional WMH volumes..."
JHU_STATS="${STATS_OUT}/wmh_jhu_stats.csv"
JHU_STAMP="${REG_OUT}/jhu_stats_method.txt"
if [ ! -f "${JHU_XML}" ]; then
    echo "ERROR: JHU atlas XML not found: ${JHU_XML}"
    exit 1
fi

# Discover the positive integer label values from the configured atlas rather
# than assuming a particular FSL release contains exactly 48 tracts. The
# standard JHU-ICBM label atlas currently contains values 1-50 (including the
# right/left tapetum at 49/50), but this remains valid for another compatible
# discrete atlas supplied through JHU_LABELS_ATLAS.
read -r jhu_min jhu_max <<< "$(fslstats "${JHU_LABELS_ATLAS}" -R)"
jhu_max_id=$(awk -v x="${jhu_max}" 'BEGIN {
    i=int(x+0.5); if (x < 1 || x-i > 0.001 || i-x > 0.001) exit 1; print i
}') || { echo "ERROR: JHU atlas does not have a positive integer maximum label: ${jhu_max}"; exit 1; }
JHU_LABEL_IDS=()
jhu_hist_values=$(
    fslstats "${JHU_LABELS_ATLAS}" -H "$((jhu_max_id + 1))" -0.5 "${jhu_max_id}.5" \
        | tr '\n' ' '
)
read -r -a JHU_HIST <<< "${jhu_hist_values}"
if [ "${#JHU_HIST[@]}" -ne "$((jhu_max_id + 1))" ]; then
    echo "ERROR: Could not enumerate JHU atlas labels from its integer histogram"
    exit 1
fi
for label_id in $(seq 1 "${jhu_max_id}"); do
    label_vox="${JHU_HIST[${label_id}]}"
    if awk -v n="${label_vox}" 'BEGIN {exit !(n > 0)}'; then
        JHU_LABEL_IDS+=("${label_id}")
    fi
done
if [ "${#JHU_LABEL_IDS[@]}" -eq 0 ]; then
    echo "ERROR: No positive labels found in ${JHU_LABELS_ATLAS}"
    exit 1
fi
jhu_label_csv=$(IFS=,; echo "${JHU_LABEL_IDS[*]}")
JHU_METHOD="atlas=$(basename "${JHU_LABELS_ATLAS}") labels=0,${jhu_label_csv} xml=$(basename "${JHU_XML}") space=FLAIR transform=mni2t1warp_plus_t12flair_postmat version=3"
# Header + explicit unlabeled row + one row per positive atlas label.
jhu_expected_lines=$((${#JHU_LABEL_IDS[@]} + 2))

if [ -s "${JHU_STATS}" ] && [ "$(wc -l < "${JHU_STATS}")" -eq "${jhu_expected_lines}" ] \
   && [ "$(cat "${JHU_STAMP}" 2>/dev/null)" = "${JHU_METHOD}" ] \
   && [ "${JHU_STATS}" -nt "${JHU_IN_FLAIR}" ] && [ "${JHU_STATS}" -nt "${WMH_MASK}" ]; then
    echo "  JHU stats up to date, skipping: ${JHU_STATS}"
else
    JHU_STATS_TMP="${JHU_STATS}.partial"
    echo "label_id,label_name,wmh_voxels,wmh_volume_mm3" > "${JHU_STATS_TMP}"

    # JHU is not a whole-white-matter parcellation. Preserve the WMH outside
    # its positive labels explicitly so JHU rows reconcile to native total WMH.
    jhu_labeled_mask="${WORK_DIR}/${SUBJ}_jhu_any_label.nii.gz"
    jhu_labeled_wmh="${WORK_DIR}/${SUBJ}_jhu_any_overlap.nii.gz"
    jhu_unlabeled_wmh="${WORK_DIR}/${SUBJ}_jhu_unlabeled.nii.gz"
    fslmaths "${JHU_IN_FLAIR}" -bin "${jhu_labeled_mask}"
    fslmaths "${WMH_MASK}" -bin -mas "${jhu_labeled_mask}" "${jhu_labeled_wmh}"
    fslmaths "${WMH_MASK}" -bin -sub "${jhu_labeled_wmh}" -bin "${jhu_unlabeled_wmh}"
    read -r jhu_unlabeled_vox jhu_unlabeled_mm3 <<< "$(fslstats "${jhu_unlabeled_wmh}" -V)"
    echo "0,\"Unlabeled\",${jhu_unlabeled_vox},${jhu_unlabeled_mm3}" >> "${JHU_STATS_TMP}"
    jhu_accounted_vox=${jhu_unlabeled_vox}

    for label_id in "${JHU_LABEL_IDS[@]}"; do
        # For an FSL label atlas, the XML index is the value stored in the image.
        # Index 0 is "Unclassified"; positive tract values are discovered above.
        label_name=$(grep -m 1 "index=\"${label_id}\"" "${JHU_XML}" \
            | sed 's/.*>\([^<]*\)<.*/\1/' \
            | tr -d '\n')
        if [ -z "${label_name}" ]; then
            echo "ERROR: No JHU label name found for atlas value ${label_id} in ${JHU_XML}"
            exit 1
        fi

        # Create binary mask for this label
        tmp_mask="${WORK_DIR}/${SUBJ}_jhu_label${label_id}.nii.gz"
        fslmaths "${JHU_IN_FLAIR}" \
            -thr ${label_id} -uthr ${label_id} -bin \
            "${tmp_mask}"

        # Count WMH voxels within this label
        tmp_overlap="${WORK_DIR}/${SUBJ}_jhu_overlap${label_id}.nii.gz"
        fslmaths "${WMH_MASK}" -mul "${tmp_mask}" "${tmp_overlap}"

        n_voxels=$(fslstats "${tmp_overlap}" -V | awk '{print $1}')
        vol_mm3=$(fslstats "${tmp_overlap}" -V | awk '{print $2}')

        echo "${label_id},\"${label_name}\",${n_voxels},${vol_mm3}" >> "${JHU_STATS_TMP}"
        jhu_accounted_vox=$((jhu_accounted_vox + n_voxels))

        # Cleanup temp files
        rm -f "${tmp_mask}" "${tmp_overlap}"
    done

    native_wmh_vox=$(fslstats "${WMH_MASK}" -V | awk '{print $1}')
    if [ "${jhu_accounted_vox}" -ne "${native_wmh_vox}" ]; then
        echo "ERROR: JHU labels + unlabeled account for ${jhu_accounted_vox} of ${native_wmh_vox} native-FLAIR WMH voxels"
        exit 1
    fi
    rm -f "${jhu_labeled_mask}" "${jhu_labeled_wmh}" "${jhu_unlabeled_wmh}"

    mv -f "${JHU_STATS_TMP}" "${JHU_STATS}"
    printf '%s\n' "${JHU_METHOD}" > "${JHU_STAMP}.partial"
    mv -f "${JHU_STAMP}.partial" "${JHU_STAMP}"
    echo "  JHU stats: ${JHU_STATS}"
fi

# ============================================================
# [6] FreeSurfer-based bullseye WMH (native FLAIR space)
#   FreeSurfer lobar annotations are extended through cerebral WM and crossed
#   with four normalized Euclidean-distance layers from lateral ventricles to
#   cortex. This follows the gsanroma FreeSurfer implementation, not the
#   original GIF/Laplace implementation of Sudre et al. The discrete result is
#   resampled FS -> T1 -> FLAIR once; the native WMH mask remains unchanged.
# ============================================================
echo ""
echo "--- [6] FreeSurfer-based bullseye WMH (native FLAIR space) ---"

BULL_LOBES_FS="${REG_OUT}/bullseye_lobes_FSspace.nii.gz"
BULL_SHELLS_FS="${REG_OUT}/bullseye_shells_FSspace.nii.gz"
BULL_FS="${REG_OUT}/bullseye_parcellation_FSspace.nii.gz"
BULL_FLAIR="${REG_OUT}/bullseye_parcellation_FLAIRspace.nii.gz"
BULL_STATS="${STATS_OUT}/wmh_bullseye_stats.csv"
BULL_STAMP="${REG_OUT}/bullseye_method.txt"
BULL_METHOD="framework=gsanroma_freesurfer lobes=lobesStrict residual_wm=nearest_same_hemisphere depth=normalized_euclidean_dvent_over_sum layers=4 space=FLAIR transform=freesurfer2t1_plus_t12flair_concat interpolation=nearestneighbour version=2"

if [ "${FORCE_STEP3}" = false ] && valid_nifti "${BULL_FLAIR}" && [ -s "${BULL_STATS}" ] \
   && [ "$(cat "${BULL_STAMP}" 2>/dev/null)" = "${BULL_METHOD}" ] \
   && [ "${BULL_STATS}" -nt "${WMH_MASK}" ] && [ "${BULL_STATS}" -nt "${BULL_FLAIR}" ]; then
    echo "  Bullseye parcellation and WMH statistics are up to date, skipping."
else
    rm -f "${BULL_STAMP}"
    BULL_FS_ROOT="${WORK_DIR}/${SUBJ}_bullseye_subjects"
    BULL_LOCAL="${BULL_FS_ROOT}/${SUBJ}"
    mkdir -p "${BULL_LOCAL}/mri" "${BULL_LOCAL}/label" "${BULL_LOCAL}/surf"
    for relative in mri/aseg.mgz mri/ribbon.mgz label/lh.aparc.annot label/rh.aparc.annot \
                    surf/lh.white surf/rh.white surf/lh.pial surf/rh.pial; do
        ln -sfn "${FS_OUT}/${relative}" "${BULL_LOCAL}/${relative}"
    done

    echo "  Creating subject-specific lobar annotations..."
    SUBJECTS_DIR="${BULL_FS_ROOT}" mri_annotation2label \
        --subject "${SUBJ}" --hemi lh --annotation aparc --lobesStrict lobes
    SUBJECTS_DIR="${BULL_FS_ROOT}" mri_annotation2label \
        --subject "${SUBJ}" --hemi rh --annotation aparc --lobesStrict lobes

    BULL_RAW="${WORK_DIR}/${SUBJ}_bullseye_lobes_aseg.nii.gz"
    echo "  Extending lobar annotations into subject white matter..."
    SUBJECTS_DIR="${BULL_FS_ROOT}" mri_aparc2aseg \
        --s "${SUBJ}" --annot lobes --labelwm --wmparc-dmax 1000 \
        --rip-unknown --hypo-as-wm --o "${BULL_RAW}"

    echo "  Constructing four ventricle-to-cortex layers and 36 bullseye parcels..."
    "${BULLSEYE_PYTHON}" "${BULLSEYE_SCRIPT}" build \
        --lobes-aseg "${BULL_RAW}" \
        --out-lobes "${BULL_LOBES_FS}" \
        --out-shells "${BULL_SHELLS_FS}" \
        --out-bullseye "${BULL_FS}"

    echo "  Transforming bullseye labels directly to native FLAIR space..."
    flirt -in "${BULL_FS}" -ref "${FLAIR}" -out "${BULL_FLAIR}" \
        -init "${FS_TO_FLAIR_MAT}" -applyxfm -interp nearestneighbour

    echo "  Counting native-FLAIR WMH in bullseye parcels..."
    "${BULLSEYE_PYTHON}" "${BULLSEYE_SCRIPT}" count \
        --labels "${BULL_FLAIR}" --wmh "${WMH_MASK}" --out-csv "${BULL_STATS}"
    printf '%s\n' "${BULL_METHOD}" > "${BULL_STAMP}.partial"
    mv -f "${BULL_STAMP}.partial" "${BULL_STAMP}"
    echo "  Bullseye stats: ${BULL_STATS}"
fi

echo ""
printf '%s\n' "${STEP3_METHOD}" > "${STEP3_STAMP}.partial"
mv -f "${STEP3_STAMP}.partial" "${STEP3_STAMP}"
echo "  Step 3 complete for ${SUBJ}"

#!/bin/bash
# Per-visit WMH quality checks, using the source PL method with a local
# environment supplied by 01_wmh/session_env.sh.
# ============================================================
# Step 5: Quality Control
# - Checks expected images are non-empty and readable
# - Evaluates FLAIR->T1 affine plausibility without using translation alone
# - Evaluates T1->MNI brain overlap and nonlinear-warp Jacobians
# - Generates direct anatomical and atlas registration snapshots
# - Writes per-subject JSON for HTML report
# Run after regional_stats.sh for the selected BIDS visit.
# ============================================================

set -euo pipefail
source "${PIPE:?}/01_wmh/session_env.sh"

load_fsl
load_freesurfer
export FS_LICENSE="${FS_LICENSE}"

# --- Load the exact configured-session inputs selected during setup ---
load_manifest_input
echo "QC: ${SUBJ}"
echo "  Site: ${SITE}"

# --- Paths ---
LST_OUT="${DERIV_DIR}/${SUBJ}/lst_ai"
FS_OUT="${DERIV_DIR}/${SUBJ}/freesurfer/${SUBJ}"
REG_OUT="${DERIV_DIR}/${SUBJ}/registrations"
STATS_OUT="${DERIV_DIR}/${SUBJ}/regional_stats"
QC_OUT="${DERIV_DIR}/${SUBJ}/qc"
mkdir -p "${QC_OUT}"

T1_BIDS="${T1}"
WMH_MASK="${LST_OUT}/wmh_mask.nii.gz"
WMH_PROB="${LST_OUT}/wmh_prob.nii.gz"
WMH_IN_T1="${REG_OUT}/wmh_mask_T1space.nii.gz"
WMH_IN_MNI="${REG_OUT}/wmh_mask_MNI.nii.gz"
FLAIR2T1_MAT="${REG_OUT}/flair2t1.mat"
FLAIR_IN_T1="${REG_OUT}/flair_in_T1.nii.gz"
T12MNI_AFF="${REG_OUT}/t1_to_mni_affine.mat"
T12MNI_WARP="${REG_OUT}/t1_to_mni_warp.nii.gz"
MNI2T1_WARP="${REG_OUT}/mni_to_t1_warp.nii.gz"
T1_IN_MNI="${REG_OUT}/t1_in_mni_1mm.nii.gz"
JHU_IN_T1="${REG_OUT}/jhu_labels_T1space.nii.gz"
JHU_IN_FLAIR="${REG_OUT}/jhu_labels_FLAIRspace.nii.gz"
LOBAR_IN_FLAIR="${REG_OUT}/mni_lobar_LR_FLAIRspace.nii.gz"
WMPARC_IN_FLAIR="${REG_OUT}/wmparc_FLAIRspace.nii.gz"
BULLSEYE_IN_FLAIR="${REG_OUT}/bullseye_parcellation_FLAIRspace.nii.gz"
T1_BRAINMASK="${REG_OUT}/t1_bids_brainmask_from_wmparc.nii.gz"
BIANCA_MASK_FLAIR="${REG_OUT}/wm_mask_bianca_FLAIRspace.nii.gz"
WMPARC="${FS_OUT}/mri/wmparc.mgz"
MNI_REF="${FSLDIR}/data/standard/MNI152_T1_1mm.nii.gz"
MNI_BRAIN_MASK="${FSLDIR}/data/standard/MNI152_T1_1mm_brain_mask.nii.gz"
MNI_BRAIN_MASK_2MM="${FSLDIR}/data/standard/MNI152_T1_2mm_brain_mask.nii.gz"

# ============================================================
# Helper: write a QC flag to JSON accumulator
# ============================================================
JSON_TMP="${QC_OUT}/qc_metrics.json"

# Start JSON object
cat > "${JSON_TMP}" <<JSONEOF
{
  "site": "${SITE}",
  "subject": "${SUBJ}",
  "session": "${SESSION}",
  "checks": {},
  "metrics": {},
  "images": {}
}
JSONEOF

# Python helper for JSON updates (avoids bash JSON headaches)
update_json() {
    python3 - "$@" <<'PYEOF'
import sys, json
jfile = sys.argv[1]
section = sys.argv[2]
key = sys.argv[3]
val = sys.argv[4]
with open(jfile) as f:
    d = json.load(f)
# try numeric
try:
    val = float(val)
except:
    pass
d[section][key] = val
with open(jfile, 'w') as f:
    json.dump(d, f, indent=2)
PYEOF
}

# ============================================================
# 1. File existence checks
# ============================================================
echo "--- Checking file existence ---"

check_file() {
    local label="$1"
    local path="$2"
    if [ -s "${path}" ]; then
        sz=$(du -sh "${path}" 2>/dev/null | cut -f1)
        update_json "${JSON_TMP}" "checks" "${label}" "PASS (${sz})"
        echo "  PASS  ${label}"
    else
        update_json "${JSON_TMP}" "checks" "${label}" "FAIL - missing"
        echo "  FAIL  ${label}: ${path}"
    fi
}

check_image() {
    local label="$1"
    local path="$2"
    if [ ! -s "${path}" ]; then
        update_json "${JSON_TMP}" "checks" "${label}" "FAIL - missing or empty"
        echo "  FAIL  ${label}: missing or empty: ${path}"
    elif ! fslhd "${path}" >/dev/null 2>&1; then
        update_json "${JSON_TMP}" "checks" "${label}" "FAIL - unreadable image"
        echo "  FAIL  ${label}: unreadable image: ${path}"
    else
        local sz
        sz=$(du -sh "${path}" 2>/dev/null | cut -f1)
        update_json "${JSON_TMP}" "checks" "${label}" "PASS (${sz})"
        echo "  PASS  ${label}"
    fi
}

check_fs_image() {
    local label="$1"
    local path="$2"
    if [ ! -s "${path}" ]; then
        update_json "${JSON_TMP}" "checks" "${label}" "FAIL - missing or empty"
        echo "  FAIL  ${label}: missing or empty: ${path}"
    elif ! mri_info "${path}" >/dev/null 2>&1; then
        update_json "${JSON_TMP}" "checks" "${label}" "FAIL - unreadable FreeSurfer image"
        echo "  FAIL  ${label}: unreadable FreeSurfer image: ${path}"
    else
        local sz
        sz=$(du -sh "${path}" 2>/dev/null | cut -f1)
        update_json "${JSON_TMP}" "checks" "${label}" "PASS (${sz})"
        echo "  PASS  ${label}"
    fi
}

check_image "flair_input"       "${FLAIR}"
check_image "t1_input"          "${T1_BIDS}"
check_image "wmh_mask_flair"    "${WMH_MASK}"
check_image "wmh_prob_flair"    "${WMH_PROB}"
check_image "wmh_mask_t1"       "${WMH_IN_T1}"
check_image "wmh_mask_mni"      "${WMH_IN_MNI}"
check_file "flair2t1_mat"      "${FLAIR2T1_MAT}"
check_image "flair_in_t1"       "${FLAIR_IN_T1}"
check_file "t12mni_mat"        "${T12MNI_AFF}"
check_image "t12mni_warp"       "${T12MNI_WARP}"
check_image "mni2t1_warp"       "${MNI2T1_WARP}"
check_image "t1_in_mni"         "${T1_IN_MNI}"
check_image "jhu_labels_t1"     "${JHU_IN_T1}"
check_image "jhu_labels_flair"  "${JHU_IN_FLAIR}"
check_image "lobar_labels_flair" "${LOBAR_IN_FLAIR}"
check_image "wmparc_labels_flair" "${WMPARC_IN_FLAIR}"
check_image "bullseye_labels_flair" "${BULLSEYE_IN_FLAIR}"
check_image "t1_brain_mask"     "${T1_BRAINMASK}"
check_image "bianca_mask_flair" "${BIANCA_MASK_FLAIR}"
check_fs_image "wmparc"         "${WMPARC}"
check_file "wmh_wmparc_stats"  "${STATS_OUT}/wmh_wmparc_stats.txt"
check_file "wmh_jhu_stats"     "${STATS_OUT}/wmh_jhu_stats.csv"
check_file "wmh_bullseye_stats" "${STATS_OUT}/wmh_bullseye_stats.csv"

# FreeSurfer completion check — use wmparc.mgz as proof of completion
# (recon-all.log may not exist when using --fs-exist with fMRIPrep output)
if [ -s "${WMPARC}" ] && mri_info "${WMPARC}" >/dev/null 2>&1; then
    update_json "${JSON_TMP}" "checks" "freesurfer_complete" "PASS"
    echo "  PASS  freesurfer_complete"
else
    update_json "${JSON_TMP}" "checks" "freesurfer_complete" "FAIL - wmparc.mgz not found"
    echo "  FAIL  freesurfer_complete"
fi

# ============================================================
# 2. WMH volume metrics
# ============================================================
echo "--- WMH volume metrics ---"

if [ -s "${WMH_MASK}" ] && fslhd "${WMH_MASK}" >/dev/null 2>&1; then
    # Primary volumes are measured on LST-AI's native FLAIR grid, not after
    # interpolation into T1 space.
    wmh_vox=$(fslstats "${WMH_MASK}" -V | awk '{print $1}')
    wmh_mm3=$(fslstats "${WMH_MASK}" -V | awk '{print $2}')
    wmh_mean_prob="NA"
    if [ -s "${WMH_PROB}" ] && fslhd "${WMH_PROB}" >/dev/null 2>&1; then
        wmh_mean_prob=$(fslstats "${WMH_PROB}" -k "${WMH_MASK}" -M)
    fi

    update_json "${JSON_TMP}" "metrics" "wmh_voxels"   "${wmh_vox}"
    update_json "${JSON_TMP}" "metrics" "wmh_mm3"      "${wmh_mm3}"
    update_json "${JSON_TMP}" "metrics" "wmh_mean_prob" "${wmh_mean_prob}"

    # Flag if suspiciously empty or huge (>200cc is extreme)
    if [ "${wmh_vox}" -eq 0 ]; then
        update_json "${JSON_TMP}" "checks" "wmh_nonzero" "WARN - WMH mask is empty (zero WMH, verify visually)"
        echo "  WARN  wmh_nonzero: mask is empty (may be genuine zero-WMH subject)"
    elif (( $(echo "${wmh_mm3} > 200000" | bc -l) )); then
        update_json "${JSON_TMP}" "checks" "wmh_nonzero" "WARN - WMH > 200cc, check for mask overflow"
        echo "  WARN  wmh_nonzero: ${wmh_mm3} mm3 > 200cc"
    else
        update_json "${JSON_TMP}" "checks" "wmh_nonzero" "PASS"
        echo "  PASS  wmh_nonzero: ${wmh_mm3} mm3"
    fi

    # The BIANCA helper mask is an optional false-positive exclusion, not the
    # primary biological definition. Quantify and display what it removes.
    BIANCA_RETAINED="${QC_OUT}/wmh_bianca_retained_FLAIR.nii.gz"
    BIANCA_EXCLUDED="${QC_OUT}/wmh_bianca_excluded_FLAIR.nii.gz"
    if [ -s "${BIANCA_MASK_FLAIR}" ] && fslhd "${BIANCA_MASK_FLAIR}" >/dev/null 2>&1; then
        fslmaths "${WMH_MASK}" -bin -mas "${BIANCA_MASK_FLAIR}" "${BIANCA_RETAINED}"
        fslmaths "${WMH_MASK}" -bin -sub "${BIANCA_RETAINED}" -bin "${BIANCA_EXCLUDED}"
        read -r bianca_retained_vox bianca_retained_mm3 <<< "$(fslstats "${BIANCA_RETAINED}" -V)"
        read -r bianca_excluded_vox bianca_excluded_mm3 <<< "$(fslstats "${BIANCA_EXCLUDED}" -V)"
        update_json "${JSON_TMP}" "metrics" "bianca_masked_wmh_mm3" "${bianca_retained_mm3}"
        update_json "${JSON_TMP}" "metrics" "bianca_excluded_wmh_mm3" "${bianca_excluded_mm3}"
        if [ "${wmh_vox}" -gt 0 ]; then
            bianca_excluded_pct=$(awk -v e="${bianca_excluded_vox}" -v t="${wmh_vox}" \
                'BEGIN {printf "%.6f", 100 * e / t}')
            update_json "${JSON_TMP}" "metrics" "bianca_excluded_wmh_percent" "${bianca_excluded_pct}"
            if awk -v p="${bianca_excluded_pct}" -v w="${BIANCA_EXCLUDED_WARN_PERCENT:-10}" \
                'BEGIN { exit !(p > w) }'; then
                update_json "${JSON_TMP}" "checks" "bianca_excluded_fraction" "WARN - BIANCA mask removes ${bianca_excluded_pct}% of WMH; review retained/excluded overlays"
                echo "  WARN  bianca_excluded_fraction: ${bianca_excluded_pct}%"
            else
                update_json "${JSON_TMP}" "checks" "bianca_excluded_fraction" "PASS (${bianca_excluded_pct}% removed)"
                echo "  PASS  bianca_excluded_fraction: ${bianca_excluded_pct}%"
            fi
        else
            update_json "${JSON_TMP}" "metrics" "bianca_excluded_wmh_percent" "NA"
            update_json "${JSON_TMP}" "checks" "bianca_excluded_fraction" "INFO - undefined because total WMH is zero"
        fi
    else
        update_json "${JSON_TMP}" "checks" "bianca_excluded_fraction" "FAIL - BIANCA mask missing or unreadable"
    fi
fi

# ============================================================
# 3. Registration checks
# ============================================================
echo "--- Registration matrix checks ---"

QC_PYTHON=""
for candidate in "${FSLDIR}/bin/fslpython" "${FSLDIR}/bin/python" "$(command -v python3 || true)"; do
    if [ -n "${candidate}" ] && [ -x "${candidate}" ] && "${candidate}" -c "import numpy" >/dev/null 2>&1; then
        QC_PYTHON="${candidate}"
        break
    fi
done

check_affine_matrix() {
    local label="$1"
    local mat="$2"
    local max_rotation="$3"
    if [ ! -s "${mat}" ]; then
        update_json "${JSON_TMP}" "checks" "${label}_reg" "FAIL - matrix not found"
        return
    fi
    if [ -z "${QC_PYTHON}" ]; then
        update_json "${JSON_TMP}" "checks" "${label}_reg" "FAIL - no Python with numpy"
        return
    fi

    local result
    if ! result=$("${QC_PYTHON}" - "${mat}" "${max_rotation}" <<'PYQC'
import sys
import numpy as np

try:
    m = np.loadtxt(sys.argv[1])
    if m.shape != (4, 4) or not np.isfinite(m).all():
        raise ValueError("matrix is not a finite 4x4 matrix")
    a = m[:3, :3]
    u, scales, vt = np.linalg.svd(a)
    rotation = u @ vt
    reflected = np.linalg.det(rotation) < 0
    angle = np.degrees(np.arccos(np.clip((np.trace(rotation) - 1.0) / 2.0, -1, 1)))
    det = np.linalg.det(a)
    translation = np.linalg.norm(m[:3, 3])
    ok = (not reflected and det > 0 and angle <= float(sys.argv[2])
          and scales.min() >= 0.5 and scales.max() <= 2.0)
    print(f"{translation:.4f}\t{det:.6f}\t{angle:.4f}\t{scales.min():.6f}\t{scales.max():.6f}\t{int(reflected)}\t{int(ok)}")
except Exception as exc:
    print(str(exc), file=sys.stderr)
    sys.exit(1)
PYQC
    ); then
        update_json "${JSON_TMP}" "checks" "${label}_reg" "FAIL - invalid affine matrix"
        echo "  FAIL  ${label}_reg: invalid affine matrix"
        return
    fi

    local trans det angle scale_min scale_max reflected ok
    IFS=$'\t' read -r trans det angle scale_min scale_max reflected ok <<< "${result}"
    update_json "${JSON_TMP}" "metrics" "${label}_translation_mm" "${trans}"
    update_json "${JSON_TMP}" "metrics" "${label}_determinant" "${det}"
    update_json "${JSON_TMP}" "metrics" "${label}_rotation_deg" "${angle}"
    update_json "${JSON_TMP}" "metrics" "${label}_scale_min" "${scale_min}"
    update_json "${JSON_TMP}" "metrics" "${label}_scale_max" "${scale_max}"

    if [ "${ok}" -eq 1 ]; then
        # Translation is deliberately informational. Header origins and field of
        # view make a universal translation threshold scientifically invalid,
        # especially for subject-to-template registration.
        update_json "${JSON_TMP}" "checks" "${label}_reg" "PASS - plausible affine; translation informational (${trans}mm)"
        echo "  PASS  ${label}_reg: rotation=${angle}deg scales=${scale_min}-${scale_max}; translation=${trans}mm (informational)"
    else
        update_json "${JSON_TMP}" "checks" "${label}_reg" "FAIL - implausible affine (det=${det}, rotation=${angle}deg, scales=${scale_min}-${scale_max})"
        echo "  FAIL  ${label}_reg: implausible affine"
    fi
}

check_affine_matrix "flair2t1" "${FLAIR2T1_MAT}" 60
check_affine_matrix "t12mni"   "${T12MNI_AFF}" 45

# T1 brain overlap after the nonlinear warp. This is a coarse automated guard;
# direct template-edge inspection remains required.
T1_BRAINMASK_MNI="${QC_OUT}/t1_brainmask_MNI.nii.gz"
if [ -s "${T1_BRAINMASK}" ] && [ -s "${T12MNI_WARP}" ]; then
    if applywarp --in="${T1_BRAINMASK}" --ref="${MNI_REF}" --warp="${T12MNI_WARP}" \
        --out="${T1_BRAINMASK_MNI}" --interp=nn; then
        t1_brain_vox=$(fslstats "${T1_BRAINMASK_MNI}" -V | awk '{print $1}')
        mni_brain_vox=$(fslstats "${MNI_BRAIN_MASK}" -V | awk '{print $1}')
        overlap_vox=$(fslstats "${T1_BRAINMASK_MNI}" -k "${MNI_BRAIN_MASK}" -V | awk '{print $1}')
        brain_dice=$(awk -v a="${t1_brain_vox}" -v b="${mni_brain_vox}" -v i="${overlap_vox}" \
            'BEGIN { if (a+b>0) printf "%.6f", 2*i/(a+b); else print "0" }')
        update_json "${JSON_TMP}" "metrics" "t1_mni_brain_dice" "${brain_dice}"
        if awk -v d="${brain_dice}" 'BEGIN { exit !(d < 0.80) }'; then
            update_json "${JSON_TMP}" "checks" "t1_mni_brain_overlap" "WARN - low brain-mask Dice (${brain_dice}); inspect template overlay"
            echo "  WARN  t1_mni_brain_overlap: Dice=${brain_dice}"
        else
            update_json "${JSON_TMP}" "checks" "t1_mni_brain_overlap" "PASS (Dice=${brain_dice})"
            echo "  PASS  t1_mni_brain_overlap: Dice=${brain_dice}"
        fi
    else
        update_json "${JSON_TMP}" "checks" "t1_mni_brain_overlap" "FAIL - could not warp T1 brain mask"
    fi
else
    update_json "${JSON_TMP}" "checks" "t1_mni_brain_overlap" "FAIL - brain mask or warp unavailable"
fi

# A valid FNIRT deformation must not fold. Also report the fraction with very
# large/small local volume change for visual follow-up.
JACOBIAN="${QC_OUT}/t1_to_mni_jacobian.nii.gz"
if [ -s "${T12MNI_WARP}" ] && fnirtfileutils --in="${T12MNI_WARP}" --jac="${JACOBIAN}"; then
    jac_total=$(fslstats "${JACOBIAN}" -k "${MNI_BRAIN_MASK_2MM}" -V | awk '{print $1}')
    jac_positive=$(fslstats "${JACOBIAN}" -k "${MNI_BRAIN_MASK_2MM}" -l 0 -V | awk '{print $1}')
    jac_plausible=$(fslstats "${JACOBIAN}" -k "${MNI_BRAIN_MASK_2MM}" -l 0.2 -u 5 -V | awk '{print $1}')
    read -r jac_min jac_max <<< "$(fslstats "${JACOBIAN}" -k "${MNI_BRAIN_MASK_2MM}" -R)"
    jac_mean=$(fslstats "${JACOBIAN}" -k "${MNI_BRAIN_MASK_2MM}" -M)
    jac_nonpositive=$(awk -v n="${jac_total}" -v p="${jac_positive}" 'BEGIN { print n-p }')
    jac_extreme_pct=$(awk -v n="${jac_total}" -v p="${jac_plausible}" \
        'BEGIN { if (n>0) printf "%.6f", 100*(n-p)/n; else print "100" }')
    update_json "${JSON_TMP}" "metrics" "t1_mni_jacobian_min" "${jac_min}"
    update_json "${JSON_TMP}" "metrics" "t1_mni_jacobian_max" "${jac_max}"
    update_json "${JSON_TMP}" "metrics" "t1_mni_jacobian_mean" "${jac_mean}"
    update_json "${JSON_TMP}" "metrics" "t1_mni_jacobian_nonpositive_voxels" "${jac_nonpositive}"
    update_json "${JSON_TMP}" "metrics" "t1_mni_jacobian_extreme_percent" "${jac_extreme_pct}"
    if [ "${jac_nonpositive}" -gt 0 ]; then
        update_json "${JSON_TMP}" "checks" "t1_mni_jacobian" "FAIL - ${jac_nonpositive} non-positive voxels inside MNI brain"
        echo "  FAIL  t1_mni_jacobian: ${jac_nonpositive} non-positive voxels"
    elif awk -v p="${jac_extreme_pct}" 'BEGIN { exit !(p > 1.0) }'; then
        update_json "${JSON_TMP}" "checks" "t1_mni_jacobian" "WARN - ${jac_extreme_pct}% outside broad 0.2-5 range"
        echo "  WARN  t1_mni_jacobian: ${jac_extreme_pct}% extreme voxels"
    else
        update_json "${JSON_TMP}" "checks" "t1_mni_jacobian" "PASS"
        echo "  PASS  t1_mni_jacobian"
    fi
else
    update_json "${JSON_TMP}" "checks" "t1_mni_jacobian" "FAIL - Jacobian could not be generated"
    echo "  FAIL  t1_mni_jacobian: could not generate Jacobian"
fi

# ============================================================
# 4. PNG snapshots
# ============================================================
echo "--- Generating PNG snapshots ---"

# Use FSL slicer for headless rendering
# slicer <main_img> <overlay> -s 2 -x 0.4 sl1.png -x 0.5 sl2.png ...

render_snapshot() {
    local label="$1"
    local bg="$2"
    local overlay="$3"   # empty string = no overlay
    local out_png="${QC_OUT}/${label}.png"

    if [ ! -f "${bg}" ]; then
        echo "  SKIP  snapshot ${label}: background not found"
        return
    fi

    if [ -n "${overlay}" ] && [ -f "${overlay}" ]; then
        # Overlay in red: use slicer with -l for LUT
        slicer "${bg}" "${overlay}" \
            -l "${FSLDIR}/etc/luts/ramp.lut" \
            -s 2 \
            -x 0.35 "${QC_OUT}/_sl_x1.png" \
            -x 0.50 "${QC_OUT}/_sl_x2.png" \
            -x 0.65 "${QC_OUT}/_sl_x3.png" \
            -y 0.35 "${QC_OUT}/_sl_y1.png" \
            -y 0.50 "${QC_OUT}/_sl_y2.png" \
            -y 0.65 "${QC_OUT}/_sl_y3.png" \
            -z 0.35 "${QC_OUT}/_sl_z1.png" \
            -z 0.50 "${QC_OUT}/_sl_z2.png" \
            -z 0.65 "${QC_OUT}/_sl_z3.png"
    else
        slicer "${bg}" \
            -s 2 \
            -x 0.35 "${QC_OUT}/_sl_x1.png" \
            -x 0.50 "${QC_OUT}/_sl_x2.png" \
            -x 0.65 "${QC_OUT}/_sl_x3.png" \
            -y 0.35 "${QC_OUT}/_sl_y1.png" \
            -y 0.50 "${QC_OUT}/_sl_y2.png" \
            -y 0.65 "${QC_OUT}/_sl_y3.png" \
            -z 0.35 "${QC_OUT}/_sl_z1.png" \
            -z 0.50 "${QC_OUT}/_sl_z2.png" \
            -z 0.65 "${QC_OUT}/_sl_z3.png"
    fi

    pngappend \
        "${QC_OUT}/_sl_x1.png" + "${QC_OUT}/_sl_x2.png" + "${QC_OUT}/_sl_x3.png" \
        - "${QC_OUT}/_sl_y1.png" + "${QC_OUT}/_sl_y2.png" + "${QC_OUT}/_sl_y3.png" \
        - "${QC_OUT}/_sl_z1.png" + "${QC_OUT}/_sl_z2.png" + "${QC_OUT}/_sl_z3.png" \
        "${out_png}"

    rm -f "${QC_OUT}"/_sl_*.png
    update_json "${JSON_TMP}" "images" "${label}" "${out_png}"
    echo "  OK    snapshot: ${out_png}"
}

make_edge_overlay() {
    local source_image="$1"
    local output_image="$2"
    local edge_tmp="${QC_OUT}/_edge_tmp.nii.gz"
    fslmaths "${source_image}" -edge -abs "${edge_tmp}"
    local edge_threshold
    edge_threshold=$(fslstats "${edge_tmp}" -P 90)
    fslmaths "${edge_tmp}" -thr "${edge_threshold}" -bin "${output_image}"
    rm -f "${edge_tmp}"
}

# Snapshot 1: FLAIR with WMH mask overlay (in FLAIR space)
render_snapshot "flair_wmh_overlay"   "${FLAIR}"      "${WMH_MASK}"

# Sensitivity-mask QC: inspect retained and removed lesion voxels separately.
if [ -s "${BIANCA_RETAINED:-}" ]; then
    render_snapshot "flair_bianca_retained_overlay" "${FLAIR}" "${BIANCA_RETAINED}"
fi
if [ -s "${BIANCA_EXCLUDED:-}" ]; then
    render_snapshot "flair_bianca_excluded_overlay" "${FLAIR}" "${BIANCA_EXCLUDED}"
fi

# Snapshot 2: T1 with WMH mask overlay (after FLAIR→T1 reg)
render_snapshot "t1_wmh_overlay"      "${T1_BIDS}"    "${WMH_IN_T1}"

# Snapshot 3: nonlinearly registered T1 with WMH in MNI space
render_snapshot "t1_in_mni"            "${T1_IN_MNI}" "${WMH_IN_MNI}"

# Snapshot 4: registered FLAIR anatomy edges directly over native T1.
if [ -s "${FLAIR_IN_T1}" ]; then
    make_edge_overlay "${FLAIR_IN_T1}" "${QC_OUT}/flair_in_t1_edges.nii.gz"
    render_snapshot "flair_t1_alignment" "${T1_BIDS}" "${QC_OUT}/flair_in_t1_edges.nii.gz"
fi

# Snapshot 5: MNI anatomical edges over the nonlinearly warped T1.
if [ -s "${T1_IN_MNI}" ]; then
    make_edge_overlay "${MNI_REF}" "${QC_OUT}/mni_template_edges.nii.gz"
    render_snapshot "t1_mni_alignment" "${T1_IN_MNI}" "${QC_OUT}/mni_template_edges.nii.gz"
fi

# Snapshot 6: the actual discrete JHU labels used for regional measurements,
# shown on the native FLAIR grid to validate the complete MNI -> T1 -> FLAIR chain.
render_snapshot "jhu_flair_alignment" "${FLAIR}" "${JHU_IN_FLAIR}"

# Snapshot 7: subject-specific bullseye parcels actually used for measurement.
render_snapshot "bullseye_flair_alignment" "${FLAIR}" "${BULLSEYE_IN_FLAIR}"

update_json "${JSON_TMP}" "checks" "registration_visual_review" "INFO - human review required for FLAIR-to-T1, T1-to-MNI, native-FLAIR JHU, and bullseye overlays"
update_json "${JSON_TMP}" "checks" "qc_complete" "PASS"

echo ""
echo "QC complete for ${SUBJ}"
echo "JSON: ${JSON_TMP}"

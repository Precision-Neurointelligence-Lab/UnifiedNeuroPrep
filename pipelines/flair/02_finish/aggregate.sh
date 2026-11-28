#!/bin/bash
# Copied unchanged (apart from this note) from original/scripts/04_aggregate.sh (lab WMH pipeline, release 2026-10-26).
# Run by 02_finish/finish.sbatch with WMH_PIPELINE_CONFIG = a generated config: DERIV_ROOT/<DATASET>/<session tag>
# links to the session bases, the manifests list the finished sessions (site = dataset, subject = sub-X_ses-Y).
# Aggregate results across all configured sites. Combined tables always
# identify rows by site, subject, and session; per-site copies are also made.

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${WMH_PIPELINE_CONFIG:-${SCRIPT_DIR}/../config/pipeline.cfg}"

ALLOW_MISSING=false
for arg in "$@"; do
    case "${arg}" in
        --allow-missing) ALLOW_MISSING=true ;;
        *) echo "ERROR: Unknown argument: ${arg}"; echo "Usage: bash scripts/04_aggregate.sh [--allow-missing]"; exit 1 ;;
    esac
done

COHORT_MANIFEST="${ANALYSIS_MANIFEST:-${INPUT_MANIFEST}}"
if [ ! -f "${COHORT_MANIFEST}" ]; then
    echo "ERROR: Analysis manifest not found: ${COHORT_MANIFEST}"
    echo "Create it explicitly from INPUT_MANIFEST after subject-level QC."
    exit 1
fi
expected_header=$'site\tsubject\tsession\tt1_path\tflair_path\tfreesurfer_source'
if [ "$(head -1 "${COHORT_MANIFEST}")" != "${expected_header}" ]; then
    echo "ERROR: Incompatible analysis manifest schema: ${COHORT_MANIFEST}"
    exit 1
fi
if [ "$(awk -F'\t' 'NR>1 {key=$1 FS $2 FS $3; if (seen[key]++) dup++} END {print dup+0}' "${COHORT_MANIFEST}")" -ne 0 ]; then
    echo "ERROR: Duplicate site/subject/session records in analysis manifest: ${COHORT_MANIFEST}"
    exit 1
fi
if [ "$(awk -F'\t' 'NR>1 {n++} END {print n+0}' "${COHORT_MANIFEST}")" -eq 0 ]; then
    echo "ERROR: Analysis manifest contains no subjects: ${COHORT_MANIFEST}"
    exit 1
fi
while IFS=$'\t' read -r site subj session t1 flair fs_source; do
    [ "${site}" = "site" ] && continue
    if ! awk -F'\t' -v s="${site}" -v p="${subj}" -v e="${session}" \
        'NR>1 && $1==s && $2==p && $3==e {found=1} END {exit !found}' "${INPUT_MANIFEST}"; then
        echo "ERROR: Analysis subject is not present in the processing manifest: ${site}/${subj}/${session}"
        exit 1
    fi
done < "${COHORT_MANIFEST}"

AGG_OUT="${DERIV_ROOT}/group_stats"
mkdir -p "${AGG_OUT}"

echo "========================================"
echo " WMH Pipeline: Multi-site Aggregation"
echo "========================================"

# 1. WMH volumes, FLAIR space (primary unmasked + BIANCA-mask sensitivity)
echo ""
echo "Aggregating WMH volume summary (FLAIR space)..."
SUMMARY_OUT="${AGG_OUT}/group_wmh_summary.csv"
SUMMARY_TMP="${SUMMARY_OUT}.partial"
SUMMARY_SOURCE_HEADER="subject,space,flair_voxel_mm3,pv_threshold_mm,secondary_mask,total_wmh_voxels,total_wmh_mm3,pv_wmh_mm3,deep_wmh_mm3,bianca_masked_wmh_mm3,bianca_masked_pv_wmh_mm3,bianca_masked_deep_wmh_mm3,bianca_excluded_wmh_mm3,bianca_excluded_wmh_percent,wmh_inside_ventricles_mm3,mean_lesion_prob"
echo "site,subject,session,${SUMMARY_SOURCE_HEADER#subject,}" > "${SUMMARY_TMP}"

n_ok=0
n_missing=0
while IFS=$'\t' read -r site subj session t1 flair fs_source; do
    [ "${site}" = "site" ] && continue
    f="${DERIV_ROOT}/${site}/${subj}/regional_stats/wmh_summary.csv"
    if [ ! -s "${f}" ]; then
        echo "  [MISSING] ${site}/${subj}/${session}"
        n_missing=$((n_missing+1))
        continue
    fi
    if [ "$(head -1 "${f}")" != "${SUMMARY_SOURCE_HEADER}" ]; then
        echo "ERROR: Stale or incompatible WMH summary schema (e.g. from the old T1-space version): ${f}"
        echo "Re-run Step 3 before aggregation."
        exit 1
    fi
    if [ "$(wc -l < "${f}")" -ne 2 ] || [ "$(tail -1 "${f}" | cut -d',' -f1)" != "${subj}" ]; then
        echo "ERROR: WMH summary must contain exactly one row for ${subj}: ${f}"
        exit 1
    fi
    while IFS= read -r data_row; do
        [ -n "${data_row}" ] && printf '%s,%s,%s,%s\n' "${site}" "${subj}" "${session}" "${data_row#*,}" >> "${SUMMARY_TMP}"
    done < <(tail -n +2 "${f}")
    n_ok=$((n_ok+1))
done < "${COHORT_MANIFEST}"
echo "  Subjects included: ${n_ok}, missing: ${n_missing}"
if [ "${n_missing}" -gt 0 ] && [ "${ALLOW_MISSING}" != true ]; then
    echo "ERROR: Refusing to publish an incomplete WMH summary (${n_missing} manifest subject(s) missing)."
    echo "Re-run Step 3, or use --allow-missing only for an explicitly partial analysis."
    exit 1
fi
# Mixed PV thresholds or secondary masks would make volumes incomparable
for col in 6 7; do   # pv_threshold_mm, secondary_mask
    vals=$(tail -n +2 "${SUMMARY_TMP}" | cut -d',' -f${col} | sort -u | tr '\n' ' ')
    if [ "$(echo ${vals} | wc -w)" -gt 1 ]; then
        echo "WARNING: $(head -1 "${SUMMARY_TMP}" | cut -d',' -f${col}) differs across subjects: ${vals}"
        echo "         Re-run Step 3 for all subjects with one setting."
    fi
done
mv -f "${SUMMARY_TMP}" "${SUMMARY_OUT}"

# 2. JHU atlas results (wide format)
echo ""
echo "Aggregating JHU regional stats..."
JHU_OUT="${AGG_OUT}/group_wmh_jhu.csv"
first_jhu=""
while IFS=$'\t' read -r site subj session t1 flair fs_source; do
    [ "${site}" = "site" ] && continue
    candidate="${DERIV_ROOT}/${site}/${subj}/regional_stats/wmh_jhu_stats.csv"
    if [ -s "${candidate}" ] && [ "$(wc -l < "${candidate}")" -gt 1 ]; then
        first_jhu="${candidate}"
        break
    fi
done < "${COHORT_MANIFEST}"

if [ -z "${first_jhu}" ]; then
    if [ "${ALLOW_MISSING}" != true ]; then
        echo "ERROR: No JHU stats found for the manifest cohort."
        exit 1
    fi
    echo "  [WARN] No JHU stats found; writing an explicit empty partial-analysis table."
    echo "site,subject,session" > "${JHU_OUT}.partial"
    mv -f "${JHU_OUT}.partial" "${JHU_OUT}"
else
    JHU_TMP="${JHU_OUT}.partial"
    JHU_SOURCE_HEADER="label_id,label_name,wmh_voxels,wmh_volume_mm3"
    if [ "$(head -1 "${first_jhu}")" != "${JHU_SOURCE_HEADER}" ]; then
        echo "ERROR: Incompatible JHU stats schema: ${first_jhu}"
        exit 1
    fi
    jhu_header="site,subject,session"
    expected_ids=""
    while IFS=',' read -r label_id label_name wmh_vox wmh_vol; do
        [ "${label_id}" = "label_id" ] && continue
        col_name=$(printf '%s' "${label_name}" | tr ' ' '_' | tr -dc '[:alnum:]_')
        jhu_header="${jhu_header},jhu_${label_id}_${col_name}_mm3"
        expected_ids="${expected_ids},${label_id}"
    done < "${first_jhu}"
    echo "${jhu_header}" > "${JHU_TMP}"

    jhu_ok=0
    jhu_missing=0
    expected_jhu_method=""
    while IFS=$'\t' read -r site subj session t1 flair fs_source; do
        [ "${site}" = "site" ] && continue
        jhu_f="${DERIV_ROOT}/${site}/${subj}/regional_stats/wmh_jhu_stats.csv"
        if [ ! -s "${jhu_f}" ]; then
            echo "  [MISSING JHU] ${site}/${subj}/${session}"
            jhu_missing=$((jhu_missing+1))
            continue
        fi
        if [ "$(head -1 "${jhu_f}")" != "${JHU_SOURCE_HEADER}" ]; then
            echo "ERROR: Incompatible JHU stats schema: ${jhu_f}"
            exit 1
        fi
        jhu_stamp="${DERIV_ROOT}/${site}/${subj}/registrations/jhu_stats_method.txt"
        jhu_method=$(cat "${jhu_stamp}" 2>/dev/null || true)
        if [[ "${jhu_method}" != *"space=FLAIR"* ]] || [[ "${jhu_method}" != *"version=3"* ]]; then
            echo "ERROR: JHU stats for ${site}/${subj} lack the native-FLAIR version=3 method stamp."
            echo "Re-run Step 3 before aggregation."
            exit 1
        fi
        if [ -z "${expected_jhu_method}" ]; then
            expected_jhu_method="${jhu_method}"
        elif [ "${jhu_method}" != "${expected_jhu_method}" ]; then
            echo "ERROR: JHU atlas/label method differs for ${site}/${subj}: ${jhu_method}"
            exit 1
        fi
        row="${site},${subj},${session}"
        actual_ids=""
        while IFS=',' read -r label_id label_name wmh_vox wmh_vol; do
            [ "${label_id}" = "label_id" ] && continue
            actual_ids="${actual_ids},${label_id}"
            row="${row},${wmh_vol}"
        done < "${jhu_f}"
        if [ "${actual_ids}" != "${expected_ids}" ]; then
            echo "ERROR: JHU label schema differs for ${site}/${subj}: ${jhu_f}"
            exit 1
        fi
        echo "${row}" >> "${JHU_TMP}"
        jhu_ok=$((jhu_ok+1))
    done < "${COHORT_MANIFEST}"
    echo "  JHU subjects included: ${jhu_ok}, missing: ${jhu_missing}"
    if [ "${jhu_missing}" -gt 0 ] && [ "${ALLOW_MISSING}" != true ]; then
        echo "ERROR: Refusing to publish an incomplete JHU aggregate."
        exit 1
    fi
    mv -f "${JHU_TMP}" "${JHU_OUT}"
fi

# 3. wmparc results
echo ""
echo "Aggregating wmparc regional stats..."
WMPARC_OUT="${AGG_OUT}/group_wmh_wmparc.csv"
declare -A parcel_cols=()
wmparc_missing=0
while IFS=$'\t' read -r site subj session t1 flair fs_source; do
    [ "${site}" = "site" ] && continue
    f="${DERIV_ROOT}/${site}/${subj}/regional_stats/wmh_wmparc_stats.txt"
    if [ ! -s "${f}" ]; then
        echo "  [MISSING wmparc] ${site}/${subj}/${session}"
        wmparc_missing=$((wmparc_missing+1))
        continue
    fi
    wmparc_stamp="${DERIV_ROOT}/${site}/${subj}/registrations/wmparc_stats_method.txt"
    if ! grep -q "space=FLAIR .*version=3" "${wmparc_stamp}" 2>/dev/null; then
        echo "ERROR: wmparc stats for ${site}/${subj} lack the native-FLAIR version=3 method stamp."
        echo "Re-run Step 3 before aggregation."
        exit 1
    fi
    while IFS= read -r line; do
        [[ "${line}" =~ ^# ]] && continue
        [ -z "${line}" ] && continue
        struct=$(awk '{print $5}' <<< "${line}")
        [[ "${struct}" =~ ^wm-(lh|rh)- ]] && parcel_cols["${struct}"]=1
    done < "${f}"
done < "${COHORT_MANIFEST}"
if [ "${wmparc_missing}" -gt 0 ] && [ "${ALLOW_MISSING}" != true ]; then
    echo "ERROR: Refusing to publish an incomplete wmparc aggregate."
    exit 1
fi

sorted_parcels=""
if [ "${#parcel_cols[@]}" -gt 0 ]; then
    sorted_parcels=$(printf '%s\n' "${!parcel_cols[@]}" | sort | tr '\n' ' ')
else
    echo "ERROR: No wm-lh-/wm-rh- parcel rows were found in the wmparc statistics."
    exit 1
fi
WMPARC_TMP="${WMPARC_OUT}.partial"
wmparc_header="site,subject,session"
for p in ${sorted_parcels}; do
    wmparc_header="${wmparc_header},${p}_wmh_mm3"
done
echo "${wmparc_header}" > "${WMPARC_TMP}"

wmparc_ok=0
while IFS=$'\t' read -r site subj session t1 flair fs_source; do
    [ "${site}" = "site" ] && continue
    f="${DERIV_ROOT}/${site}/${subj}/regional_stats/wmh_wmparc_stats.txt"
    [ ! -s "${f}" ] && continue
    declare -A subj_vals=()
    while IFS= read -r line; do
        [[ "${line}" =~ ^# ]] && continue
        [ -z "${line}" ] && continue
        struct=$(awk '{print $5}' <<< "${line}")
        if [[ "${struct}" =~ ^wm-(lh|rh)- ]]; then
            subj_vals["${struct}"]=$(awk '{printf "%.4f", $4 * $6}' <<< "${line}")
        fi
    done < "${f}"
    row="${site},${subj},${session}"
    for p in ${sorted_parcels}; do
        row="${row},${subj_vals[$p]:-0}"
    done
    echo "${row}" >> "${WMPARC_TMP}"
    wmparc_ok=$((wmparc_ok+1))
    unset subj_vals
done < "${COHORT_MANIFEST}"
mv -f "${WMPARC_TMP}" "${WMPARC_OUT}"
echo "  wmparc subjects included: ${wmparc_ok}, missing: ${wmparc_missing}"

# 4. MNI structural atlas lobar WMH. Generate primary unmasked tables and
#    explicitly named BIANCA-mask sensitivity tables, each split into all/PV/deep.
echo ""
echo "Aggregating MNI structural atlas lobar WMH (Step 3 [3])..."
LOBAR_SOURCE_HEADER="compartment,kind,structure,wmh_voxels,wmh_mm3"
LOBAR_OUTS=()

aggregate_lobar_variant() {
    local source_basename="$1"
    local output_stem="$2"
    local description="$3"
    local first_lobar=""
    local candidate
    local preflight_missing=0

    while IFS=$'\t' read -r site subj session t1 flair fs_source; do
        [ "${site}" = "site" ] && continue
        candidate="${DERIV_ROOT}/${site}/${subj}/regional_stats/${source_basename}"
        if [ ! -s "${candidate}" ]; then
            echo "  [MISSING ${description}] ${site}/${subj}/${session}"
            preflight_missing=$((preflight_missing+1))
            continue
        fi
        if [ "$(head -1 "${candidate}")" != "${LOBAR_SOURCE_HEADER}" ]; then
            echo "ERROR: Incompatible lobar stats schema: ${candidate}"
            exit 1
        fi
        for required_compartment in all pv deep; do
            if ! awk -F',' -v c="${required_compartment}" \
                'NR > 1 && $1 == c && $2 == "total" && $3 == "total" {found=1} END {exit !found}' \
                "${candidate}"; then
                echo "ERROR: ${candidate} lacks the ${required_compartment} total row"
                exit 1
            fi
        done
        local preflight_stamp="${DERIV_ROOT}/${site}/${subj}/registrations/mni_lobar_method.txt"
        if ! grep -q "space=FLAIR .*primary_mask=none secondary_mask=bianca_exclusion version=5" "${preflight_stamp}" 2>/dev/null; then
            echo "ERROR: lobar stats for ${site}/${subj} use an incompatible method: $(cat "${preflight_stamp}" 2>/dev/null || echo none)"
            echo "Re-run Step 3 before aggregation."
            exit 1
        fi
        if [ -z "${first_lobar}" ]; then
            first_lobar="${candidate}"
        fi
    done < "${COHORT_MANIFEST}"

    if [ "${preflight_missing}" -gt 0 ] && [ "${ALLOW_MISSING}" != true ]; then
        echo "ERROR: Refusing to publish incomplete ${description} lobar aggregates."
        exit 1
    fi

    if [ -z "${first_lobar}" ]; then
        echo "  [WARN] No ${description} lobar stats found; skipping."
        return
    fi

    for compartment in all pv deep; do
        local suffix=""
        [ "${compartment}" != "all" ] && suffix="_${compartment}"
        local LOBAR_OUT="${AGG_OUT}/${output_stem}${suffix}.csv"
        local LOBAR_TMP="${LOBAR_OUT}.partial"
        LOBAR_OUTS+=("${LOBAR_OUT}")

        local expected_structs
        local header
        expected_structs=$(awk -F',' -v c="${compartment}" 'NR > 1 && $1 == c {printf "%s,", $3}' "${first_lobar}")
        header=$(awk -F',' -v c="${compartment}" 'NR > 1 && $1 == c {printf ",%s_wmh_mm3", $3}' "${first_lobar}")
        echo "site,subject,session${header}" > "${LOBAR_TMP}"

        local n_ok=0
        local n_missing=0
        while IFS=$'\t' read -r site subj session t1 flair fs_source; do
            [ "${site}" = "site" ] && continue
            local f="${DERIV_ROOT}/${site}/${subj}/regional_stats/${source_basename}"
            if [ ! -s "${f}" ]; then
                n_missing=$((n_missing+1))
                continue
            fi
            if [ "$(head -1 "${f}")" != "${LOBAR_SOURCE_HEADER}" ]; then
                echo "ERROR: Incompatible lobar stats schema: ${f}"
                exit 1
            fi
            local stamp="${DERIV_ROOT}/${site}/${subj}/registrations/mni_lobar_method.txt"
            if ! grep -q "space=FLAIR .*primary_mask=none secondary_mask=bianca_exclusion version=5" "${stamp}" 2>/dev/null; then
                echo "ERROR: lobar stats for ${site}/${subj} use an incompatible method: $(cat "${stamp}" 2>/dev/null || echo none)"
                echo "Re-run Step 3 before aggregation."
                exit 1
            fi
            local actual_structs
            actual_structs=$(awk -F',' -v c="${compartment}" 'NR > 1 && $1 == c {printf "%s,", $3}' "${f}")
            if [ "${actual_structs}" != "${expected_structs}" ]; then
                echo "ERROR: lobar structure list differs for ${site}/${subj}: ${f}"
                exit 1
            fi
            local values
            values=$(awk -F',' -v c="${compartment}" 'NR > 1 && $1 == c {printf ",%s", $5}' "${f}")
            echo "${site},${subj},${session}${values}" >> "${LOBAR_TMP}"
            n_ok=$((n_ok+1))
        done < "${COHORT_MANIFEST}"
        mv -f "${LOBAR_TMP}" "${LOBAR_OUT}"
        echo "  ${description} ${compartment}: subjects included: ${n_ok}, missing: ${n_missing} -> $(basename "${LOBAR_OUT}")"
    done
}

aggregate_lobar_variant \
    "wmh_mni_lobar_stats.csv" \
    "group_wmh_mni_lobar" \
    "primary-unmasked"
aggregate_lobar_variant \
    "wmh_mni_lobar_bianca_masked_stats.csv" \
    "group_wmh_mni_lobar_bianca_masked" \
    "BIANCA-masked-sensitivity"

# 5. FreeSurfer-based bullseye results (36 parcels plus collapsed summaries).
echo ""
echo "Aggregating FreeSurfer-based bullseye WMH..."
BULL_OUT="${AGG_OUT}/group_wmh_bullseye.csv"
BULL_TMP="${BULL_OUT}.partial"
BULL_SOURCE_HEADER="kind,region,layer,wmh_voxels,wmh_mm3"
first_bull=""
while IFS=$'\t' read -r site subj session t1 flair fs_source; do
    [ "${site}" = "site" ] && continue
    candidate="${DERIV_ROOT}/${site}/${subj}/regional_stats/wmh_bullseye_stats.csv"
    if [ -s "${candidate}" ]; then first_bull="${candidate}"; break; fi
done < "${COHORT_MANIFEST}"
if [ -z "${first_bull}" ]; then
    echo "ERROR: No bullseye statistics found. Re-run Step 3."
    exit 1
fi
if [ "$(head -1 "${first_bull}")" != "${BULL_SOURCE_HEADER}" ]; then
    echo "ERROR: Incompatible bullseye schema: ${first_bull}"
    exit 1
fi
bull_expected_keys=$(awk -F',' 'NR>1 {printf "%s|%s|%s;", $1,$2,$3}' "${first_bull}")
bull_parcels=$(awk -F',' 'NR>1 && $1=="parcel" {n++} END {print n+0}' "${first_bull}")
[ "${bull_parcels}" -eq 36 ] || { echo "ERROR: Expected 36 bullseye parcels, found ${bull_parcels}: ${first_bull}"; exit 1; }
bull_header=$(awk -F',' 'NR>1 {name=$1"_"$2"_layer"$3; gsub(/[^[:alnum:]_-]/,"_",name); printf ",%s_wmh_mm3",name}' "${first_bull}")
echo "site,subject,session${bull_header}" > "${BULL_TMP}"
bull_ok=0
bull_missing=0
while IFS=$'\t' read -r site subj session t1 flair fs_source; do
    [ "${site}" = "site" ] && continue
    f="${DERIV_ROOT}/${site}/${subj}/regional_stats/wmh_bullseye_stats.csv"
    if [ ! -s "${f}" ]; then
        echo "  [MISSING bullseye] ${site}/${subj}/${session}"
        bull_missing=$((bull_missing+1))
        continue
    fi
    [ "$(head -1 "${f}")" = "${BULL_SOURCE_HEADER}" ] || { echo "ERROR: Incompatible bullseye schema: ${f}"; exit 1; }
    stamp="${DERIV_ROOT}/${site}/${subj}/registrations/bullseye_method.txt"
    if ! grep -q "framework=gsanroma_freesurfer .*residual_wm=nearest_same_hemisphere .*space=FLAIR .*version=2" "${stamp}" 2>/dev/null; then
        echo "ERROR: Missing/incompatible bullseye method stamp for ${site}/${subj}. Re-run Step 3."
        exit 1
    fi
    actual_keys=$(awk -F',' 'NR>1 {printf "%s|%s|%s;", $1,$2,$3}' "${f}")
    [ "${actual_keys}" = "${bull_expected_keys}" ] || { echo "ERROR: Bullseye region schema differs: ${f}"; exit 1; }
    values=$(awk -F',' 'NR>1 {printf ",%s",$5}' "${f}")
    echo "${site},${subj},${session}${values}" >> "${BULL_TMP}"
    bull_ok=$((bull_ok+1))
done < "${COHORT_MANIFEST}"
if [ "${bull_missing}" -gt 0 ] && [ "${ALLOW_MISSING}" != true ]; then
    echo "ERROR: Refusing to publish an incomplete bullseye aggregate."
    exit 1
fi
mv -f "${BULL_TMP}" "${BULL_OUT}"
echo "  Bullseye subjects included: ${bull_ok}, missing: ${bull_missing}"

# Write convenient site-specific copies while retaining the site column.
echo ""
echo "Writing per-site group tables..."
while IFS=$'\t' read -r site bids_dir fmriprep_fs_dir; do
    [ "${site}" = "site" ] && continue
    [ -z "${site}" ] && continue
    site_out="${DERIV_ROOT}/${site}/group_stats"
    mkdir -p "${site_out}"
    for combined in "${SUMMARY_OUT}" "${JHU_OUT}" "${WMPARC_OUT}" "${BULL_OUT}" ${LOBAR_OUTS[@]+"${LOBAR_OUTS[@]}"}; do
        [ ! -f "${combined}" ] && continue
        site_table="${site_out}/$(basename "${combined}")"
        awk -F',' -v wanted="${site}" 'NR == 1 || $1 == wanted' "${combined}" > "${site_table}.partial"
        mv -f "${site_table}.partial" "${site_table}"
    done
done < "${SITES_FILE}"

echo ""
echo "========================================"
echo " Aggregation complete"
echo "========================================"
echo "Combined tables: ${AGG_OUT}"
echo "Per-site copies: ${DERIV_ROOT}/<site>/group_stats"

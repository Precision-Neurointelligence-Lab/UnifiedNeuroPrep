# Dataset-neutral local environment for the retained PL WMH regional/QC steps.
# The launcher sets UNP_* variables for one BIDS visit and runs these steps in
# a container that has FSL, FreeSurfer, nibabel, scipy, numpy and Pillow.
PIPE=${PIPE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
LESION_THRESHOLD=${LESION_THRESHOLD:-0.5}
PV_THRESHOLD_MM=${PV_THRESHOLD_MM:-10}
MNI_LOBAR_FILL_MM=${MNI_LOBAR_FILL_MM:-20}
JHU_LABELS_ATLAS=${JHU_LABELS_ATLAS:-}
JHU_TRACTS_ATLAS=${JHU_TRACTS_ATLAS:-}
MNI_LOBAR_ATLAS=${MNI_LOBAR_ATLAS:-}
BIANCA_EXCLUDED_WARN_PERCENT=${BIANCA_EXCLUDED_WARN_PERCENT:-10}
FS_THREADS=${FS_THREADS:-2}

sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum -- "$1" | awk '{print $1}'
    else
        shasum -a 256 -- "$1" | awk '{print $1}'
    fi
}
load_fsl() {
    [ -n "${FSLDIR:-}" ] && command -v fslhd >/dev/null && command -v fnirt >/dev/null &&
        command -v make_bianca_mask >/dev/null || {
        echo "FLAIR regional analysis needs FSL and FSLDIR in its container" >&2; return 1;
    }
}
load_freesurfer() {
    command -v recon-all >/dev/null && command -v mri_convert >/dev/null &&
        command -v mri_segstats >/dev/null || {
        echo "FLAIR regional analysis needs FreeSurfer in its container" >&2; return 1;
    }
    [ -f "${FS_LICENSE:-}" ] || { echo "FreeSurfer license is missing in the container" >&2; return 1; }
    export FS_LICENSE
}
job_threads() { printf '%s\n' "${FS_THREADS}"; }
load_manifest_input() {
    SITE=${UNP_STUDY:?UNP_STUDY is required}
    SUBJ=${UNP_TAG:?UNP_TAG is required}
    SESSION=${UNP_SESSION:-}
    T1=${UNP_T1:?UNP_T1 is required}
    FLAIR=${UNP_FLAIR:?UNP_FLAIR is required}
    FMRIPREP_FS_SUBJECT=${UNP_FS_SOURCE:-}
    DERIV_DIR=$(dirname "${UNP_BASE:?UNP_BASE is required}")
    WORK_DIR=${UNP_WORK:?UNP_WORK is required}
    RUN_DIR=${UNP_RUN:?UNP_RUN is required}
    [ "$(basename "$UNP_BASE")" = "$SUBJ" ] || {
        echo "WMH output directory must end in $SUBJ" >&2; return 1;
    }
    [ -f "$T1" ] && [ -f "$FLAIR" ] || {
        echo "T1w or FLAIR input is missing for $SUBJ" >&2; return 1;
    }
    mkdir -p "$DERIV_DIR" "$WORK_DIR"
    export SITE SUBJ SESSION T1 FLAIR FMRIPREP_FS_SUBJECT DERIV_DIR WORK_DIR RUN_DIR
}

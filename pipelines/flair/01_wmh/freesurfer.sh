#!/bin/bash
# FreeSurfer of one session, for the WMH regional statistics (wmparc, aseg, ribbon, aparc, white / pial surfaces).
# Reuse a complete FreeSurfer subject when supplied, or run recon-all locally
# for this visit. An unfinished run with unchanged inputs starts over because
# recon-all cannot safely add -i to an existing subject.
set -euo pipefail
source "${PIPE:?}/01_wmh/session_env.sh"

load_manifest_input
echo "FreeSurfer: ${SUBJ}"
FS_SUBJ_DIR="${DERIV_DIR}/${SUBJ}/freesurfer"
FS_STAMP="${FS_SUBJ_DIR}/freesurfer_method.txt"
mkdir -p "${FS_SUBJ_DIR}"
REQUIRED=(mri/T1.mgz mri/wmparc.mgz mri/aseg.mgz mri/ribbon.mgz label/lh.aparc.annot label/rh.aparc.annot
          surf/lh.white surf/rh.white surf/lh.pial surf/rh.pial)
complete(){ local d=$1 r; for r in "${REQUIRED[@]}"; do [ -s "$d/$r" ] || return 1; done; }

if [ -n "${FMRIPREP_FS_SUBJECT}" ]; then
    # --- existing FreeSurfer (fs_dir): link it, never write into it ---
    SRC="${FMRIPREP_FS_SUBJECT}"
    complete "${SRC}" || { echo "ERROR: FreeSurfer at ${SRC} is incomplete (needs ${REQUIRED[*]})"; exit 1; }
    if [ -e "${FS_SUBJ_DIR}/${SUBJ}" ] && [ ! -L "${FS_SUBJ_DIR}/${SUBJ}" ]; then
        echo "ERROR: Refusing to replace an existing real FreeSurfer directory: ${FS_SUBJ_DIR}/${SUBJ}"
        exit 1
    fi
    FS_METHOD=$(printf '%s\n' "freesurfer_cache_version=2" "mode=existing" "site=${SITE}" "subject=${SUBJ}" \
        "session=${SESSION}" "source=${SRC}" "wmparc_sha256=$(sha256_file "${SRC}/mri/wmparc.mgz")")
    ln -sfn "${SRC}" "${FS_SUBJ_DIR}/${SUBJ}"
    printf '%s\n' "${FS_METHOD}" > "${FS_STAMP}.partial"; mv -f "${FS_STAMP}.partial" "${FS_STAMP}"
    echo "  Using existing FreeSurfer output: ${SRC}"
    exit 0
fi

# --- recon-all on the raw T1w ---
load_freesurfer
export SUBJECTS_DIR="${FS_SUBJ_DIR}"
FS_THREADS=${FS_THREADS:-$(job_threads)}
FS_METHOD=$(printf '%s\n' "freesurfer_cache_version=2" "mode=local-recon-all" "site=${SITE}" "subject=${SUBJ}" \
    "session=${SESSION}" "t1_path=${T1}" "t1_sha256=$(sha256_file "${T1}")" \
    "freesurfer_version=$(recon-all -version 2>/dev/null | head -1 || true)")
D="${FS_SUBJ_DIR}/${SUBJ}"
if [ -L "${D}" ]; then
    echo "ERROR: ${D} is a link to an existing FreeSurfer, but the config row has no fs_dir; remove the link first"
    exit 1
fi
if [ -d "${D}" ]; then
    if [ "$(cat "${FS_STAMP}" 2>/dev/null)" != "${FS_METHOD}" ]; then
        echo "ERROR: ${D} belongs to other inputs / another FreeSurfer version (${FS_STAMP}); archive it first"
        exit 1
    fi
    if grep -q "finished without error" "${D}/scripts/recon-all.log" 2>/dev/null && complete "${D}"; then
        echo "  recon-all output and provenance are current; skipping."
        exit 0
    fi
    # same inputs, not finished (preempted / time limit / failed): start again from the beginning
    echo "  unfinished recon-all with the same inputs: starting again (old folder moved to ${D}.unfinished)"
    rm -rf "${D}.unfinished"; mv "${D}" "${D}.unfinished"
fi
printf '%s\n' "${FS_METHOD}" > "${FS_STAMP}.partial"; mv -f "${FS_STAMP}.partial" "${FS_STAMP}"
echo "  recon-all -all with ${FS_THREADS} threads ($(recon-all -version 2>/dev/null | head -1))"
recon-all -s "${SUBJ}" -i "${T1}" -all -sd "${FS_SUBJ_DIR}" -openmp "${FS_THREADS}"
complete "${D}" || { echo "ERROR: recon-all ended but required files are missing in ${D}"; exit 1; }
rm -rf "${D}.unfinished"
echo "  FreeSurfer complete: ${D}"

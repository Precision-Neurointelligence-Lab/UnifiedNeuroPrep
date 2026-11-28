#!/bin/bash
# Per-region cortical stats for a surface atlas that recon-all does not compute (e.g. Schaefer2018 parcels or any
# other fsaverage annotation), from an EXISTING FreeSurfer subject dir (the one fMRIPrep's recon-all wrote).
# No fMRIPrep or recon-all rerun. Uses the FreeSurfer build inside your fMRIPrep image, so the numbers match the
# subject's own ?h.aparc.stats method.
#
# usage: annot_stats.sh <subject_dir> <atlas_name> [<out_stats_dir>]
#   <subject_dir>    FreeSurfer subject: needs surf/?h.{white,pial,thickness,sphere.reg}, label/?h.cortex.label, mri/
#   <atlas_name>     reads $ANNOT_DIR/?h.<atlas_name>.annot defined on fsaverage
#   <out_stats_dir>  default <subject_dir>/stats; writes ?h.<atlas_name>.stats; the mapped annotation goes to
#                    <out_stats_dir>/../label/?h.<atlas_name>.annot when that dir is writable, else next to the stats
# Per hemisphere, inside the container:
#   mri_surf2surf --srcsubject fsaverage --trgsubject <subj> --hemi h --sval-annot <fsaverage annot> --tval <subj annot>
#   mris_anatomical_stats -th3 -mgz -noglobal -cortex <subj>/label/h.cortex.label -f <out>/h.<atlas>.stats -b \
#       -a <subj annot> <subj> h white            (the flags recon-all 7.3.2 uses for ?h.aparc.stats)
# Environment (required): FMRIPREP_IMG  Apptainer image (.sif/.simg or docker://...) or a Docker tag, e.g.
#                                       nipreps/fmriprep:25.1.3 (FreeSurfer 7.3.2)
#                         FS_LICENSE    FreeSurfer license file
#                         ANNOT_DIR     folder with ?h.<atlas>.annot on fsaverage; UnifiedNeuroPrep bundles the
#                                       Schaefer2018 100-400 annotations in pipelines/smri/templates/fsaverage_annots
# Light: ~1 min and < 2 GB per session; on a shared cluster batch many sessions inside one job.
set -euo pipefail
SUBJ_DIR="$(cd "${1:?subject_dir}" && pwd)"; ATLAS="${2:?atlas_name}"
OUT="${3:-$SUBJ_DIR/stats}"; mkdir -p "$OUT"; OUT="$(cd "$OUT" && pwd)"
IMG="${FMRIPREP_IMG:?set FMRIPREP_IMG to your fMRIPrep image}"
LIC="$(cd "$(dirname "${FS_LICENSE:?set FS_LICENSE}")" && pwd)/$(basename "$FS_LICENSE")"
ANNOT_DIR="$(cd "${ANNOT_DIR:?set ANNOT_DIR}" && pwd)"
for h in lh rh; do test -f "$ANNOT_DIR/$h.$ATLAS.annot" || { echo "missing $ANNOT_DIR/$h.$ATLAS.annot" >&2; exit 1; }; done
LABEL_OUT="$(dirname "$OUT")/label"; mkdir -p "$LABEL_OUT" 2>/dev/null && [ -w "$LABEL_OUT" ] || LABEL_OUT="$OUT"
SUBJ="$(basename "$SUBJ_DIR")"
SD="$(mktemp -d "${TMPDIR:-/tmp}/annot_sd.XXXXXX")"
trap 'rm -f "$SD/$SUBJ" "$SD/fsaverage"; rmdir "$SD" 2>/dev/null || true' EXIT
ln -s "$SUBJ_DIR" "$SD/$SUBJ"
ln -s /opt/freesurfer/subjects/fsaverage "$SD/fsaverage"     # resolved inside the container
SCRIPT='set -euo pipefail
for h in lh rh; do
  mri_surf2surf --srcsubject fsaverage --trgsubject "$SUBJ" --hemi $h \
    --sval-annot "$ANNOT_DIR/$h.$ATLAS.annot" --tval "$LABEL_OUT/$h.$ATLAS.annot" > /dev/null
  mris_anatomical_stats -th3 -mgz -noglobal -cortex "$SUBJECTS_DIR/$SUBJ/label/$h.cortex.label" \
    -f "$OUT/$h.$ATLAS.stats" -b -a "$LABEL_OUT/$h.$ATLAS.annot" "$SUBJ" $h white > /dev/null
done'
MOUNTS=("$SUBJ_DIR" "$OUT" "$LABEL_OUT" "$ANNOT_DIR" "$SD" "$(dirname "$LIC")")
ENVS=(SUBJECTS_DIR="$SD" FS_LICENSE="$LIC" SUBJ="$SUBJ" ATLAS="$ATLAS" ANNOT_DIR="$ANNOT_DIR" OUT="$OUT" LABEL_OUT="$LABEL_OUT")
case "$IMG" in
  *.sif|*.simg|docker://*|oras://*)
    B=(); for m in "${MOUNTS[@]}"; do B+=(-B "$m"); done
    E=$(IFS=,; echo "${ENVS[*]}")
    apptainer exec --cleanenv "${B[@]}" --env "$E" "$IMG" bash -c "$SCRIPT" ;;
  *)
    V=(); for m in "${MOUNTS[@]}"; do V+=(-v "$m:$m"); done
    EV=(); for e in "${ENVS[@]}"; do EV+=(-e "$e"); done
    docker run --rm -u "$(id -u):$(id -g)" "${V[@]}" "${EV[@]}" --entrypoint bash "$IMG" -c "$SCRIPT" ;;
esac
for h in lh rh; do
  echo "$OUT/$h.$ATLAS.stats: $(grep -v '^#' "$OUT/$h.$ATLAS.stats" | grep -c .) rows"
done

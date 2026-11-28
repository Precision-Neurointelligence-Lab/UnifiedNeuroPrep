#!/bin/bash
# One scan: register every atlas in the catalog to this scan's DWI grid, then compute SC with both DSI Studio and MRtrix.
# Runs inside qsirecon-1.2.0.sif (called by atlas_sc.sbatch):
#   bash sc_scan.sh <CATALOG.tsv> <SCANLIST.tsv> <row, 1-based, header excluded> <NTHREADS> <TMP> [LABSTYLE=0]
#
# Uses existing QSIPrep / QSIRecon outputs only; nothing is re-tracked:
#   registration  exactly as QSIRecon 1.2.0 does it: ConformAtlas (validate qform/sform, reorient to LPS), then
#                 antsApplyTransforms with MultiLabel interpolation onto the DWI grid.
#                 NLin6 atlases: TemplateFlow NLin6->2009c transform, then QSIPrep's 2009c->ACPC transform,
#                 composed into one interpolation. 2009c atlases use only the second transform
#                 (this reproduces QSIRecon's own registration).
#   DSI Studio    dsi_studio --action=ana with the settings of QSIRecon's built-in dsi_studio_gqi
#                 (end,pass x count,ncount,mean_length,gfa) but connectivity_threshold=0. collect_sc.py adds the
#                 default 0.1% thresholded version with the same rule (verified identical to the QSIRecon output).
#   MRtrix        tck2connectome with the 4 measures of QSIRecon's built-in MRtrix spec (2 mm radial search,
#                 symmetric, SIFT2 weights), using the registered atlas renumbered 1..N (fix for bug #399).
# Each atlas has its own done markers (content = sha256 of the atlas file): a rerun only computes atlases that are
# new, changed, or unfinished.
# LABSTYLE=1: also register each NLin6 atlas the old lab way (without the NLin6->2009c step) to measure the
# misplacement; the numbers go into the QC table.
set -euo pipefail
CAT=$1; LIST=$2; LINE=$3; NT=${4:-8}; TMP=$5; LABSTYLE=${6:-0}
HERE=$(cd "$(dirname "$0")" && pwd)
NL6=$HERE/templates/tpl-MNI152NLin2009cAsym_from-MNI152NLin6Asym_mode-image_xfm.h5
# DSI Studio done markers hold '<atlas sha256> gfa-nan-fix-1' since 2026-11-03 (tools/fix_fib_nan.py: NaN gfa voxels of
# the fib set to 0 before --connectivity_value=gfa); markers without the tag are recomputed (DSI Studio part only).
DSI_TAG=gfa-nan-fix-1
log(){ echo "[$(date '+%F %T')] $*"; }

IFS=$'\t' read -r SUB SES DWIREF MASK XFM FIB TRK TCK SIFT OUT < <(sed -n "$((LINE + 1))p" "$LIST")
[ -n "${OUT:-}" ] || { echo "row $LINE of the scan list is empty or has missing columns"; exit 1; }
log "sub-$SUB ses-$SES -> $OUT"
DO_DSI=1; [ "$FIB" = - ] && DO_DSI=0
DO_MR=1; [ "$TCK" = - ] && DO_MR=0
need=("$DWIREF" "$MASK" "$XFM")
[ $DO_DSI = 1 ] && need+=("$FIB" "$TRK")
[ $DO_MR = 1 ] && need+=("$TCK" "$SIFT")
for f in "${need[@]}"; do [ -s "$f" ] || { echo "missing input: $f"; exit 1; }; done
[ "$(stat -c %s "$NL6")" = 204735104 ] || { echo "incomplete NLin6->2009c transform: $NL6"; exit 1; }
mkdir -p "$OUT"/{atlases,dsistudio/raw,mrtrix/raw} "$TMP"

# ---------- 1. register every atlas ----------
NEED_DSI=(); NEED_MR=()
while IFS=$'\t' read -r NAME FILE SPACE SHA N LABELS; do
  [ "$NAME" = name ] && continue
  P=$OUT/atlases/$NAME
  if [ "$(cat "$P.sha256" 2>/dev/null)" != "$SHA" ]; then
    rm -f "$P"_* "$P.sha256" "$OUT/dsistudio/$NAME.done" "$OUT"/dsistudio/raw/dsi.trk.gz."$NAME".* "$OUT/mrtrix/$NAME.done" "$OUT"/mrtrix/raw/"$NAME"__*
    case "$SPACE" in
      MNI152NLin6Asym)     XF=(-t "$XFM" -t "$NL6") ;;   # ANTs applies the list from the end: NLin6->2009c, then 2009c->ACPC
      MNI152NLin2009cAsym) XF=(-t "$XFM") ;;
      *) echo "$NAME: unsupported template space $SPACE"; exit 1 ;;
    esac
    python "$HERE/conform_atlas.py" "$FILE" "$TMP/${NAME}_LPS.nii.gz"
    antsApplyTransforms -d 3 -i "$TMP/${NAME}_LPS.nii.gz" -r "$DWIREF" -o "$TMP/${NAME}_warped.nii.gz" -n MultiLabel "${XF[@]}"
    LS=()
    if [ "$LABSTYLE" = 1 ] && [ "$SPACE" = MNI152NLin6Asym ]; then
      antsApplyTransforms -d 3 -i "$TMP/${NAME}_LPS.nii.gz" -r "$DWIREF" -o "$TMP/${NAME}_labstyle.nii.gz" -n MultiLabel -t "$XFM"
      LS=("$TMP/${NAME}_labstyle.nii.gz")
    fi
    python "$HERE/atlas_to_dwi.py" "$TMP/${NAME}_warped.nii.gz" "$LABELS" "$MASK" "$P" "${LS[@]}"
    echo "$SHA" > "$P.sha256"
  fi
  [ $DO_DSI = 1 ] && [ "$(cat "$OUT/dsistudio/$NAME.done" 2>/dev/null)" != "$SHA $DSI_TAG" ] && NEED_DSI+=("$NAME")
  [ $DO_MR = 1 ] && [ "$(cat "$OUT/mrtrix/$NAME.done" 2>/dev/null)" != "$SHA" ] && NEED_MR+=("$NAME")
done < "$CAT"
sha_of(){ awk -F'\t' -v n="$1" '$1 == n {print $4}' "$CAT"; }
log "registration done; DSI Studio: ${#NEED_DSI[@]} atlases to compute, MRtrix: ${#NEED_MR[@]} atlases to compute"

# ---------- 2. DSI Studio ----------
if [ ${#NEED_DSI[@]} -gt 0 ]; then
  D=$TMP/dsi; mkdir -p "$D"
  # local copy with NaN gfa voxels set to 0 (one NaN voxel makes the mean GFA of every pair whose streamlines pass it NaN)
  [ -s "$D/gqi.fib.gz" ] || python "$HERE/../tools/fix_fib_nan.py" "$FIB" "$D/gqi.fib.gz" --report "$OUT/dsistudio/fib_nan_fixed.tsv"
  [ -s "$D/dsi.trk.gz" ] || { cp "$TRK" "$D/dsi.trk.gz.part" && mv "$D/dsi.trk.gz.part" "$D/dsi.trk.gz"; }   # .part: a kill never leaves a half copy that [ -s ] trusts
  CONN=""
  for A in "${NEED_DSI[@]}"; do
    # short local paths: DSI Studio crashes on very long paths
    cp "$OUT/atlases/${A}_dseg.nii.gz" "$D/$A.nii.gz"; cp "$OUT/atlases/${A}_dseg.txt" "$D/$A.txt"
    CONN+="${CONN:+,}$D/$A.nii.gz"
  done
  log "DSI Studio: ${NEED_DSI[*]}"
  ( cd "$D" && dsi_studio --action=ana --source=gqi.fib.gz --tract=dsi.trk.gz --connectivity="$CONN" \
      --connectivity_type=end,pass --connectivity_value=count,ncount,mean_length,gfa \
      --connectivity_threshold=0 --connectivity_output=matrix --thread_count="$NT" > dsi_ana.log 2>&1 ) \
    || { tail -20 "$D/dsi_ana.log"; echo "dsi_studio failed"; exit 1; }
  for A in "${NEED_DSI[@]}"; do
    n=0
    for v in count ncount mean_length gfa; do for t in end pass; do
      f=$D/dsi.trk.gz.$A.$v.$t.connectivity.mat
      [ -s "$f" ] && { mv "$f" "$OUT/dsistudio/raw/"; n=$((n + 1)); }
    done; done
    [ $n = 8 ] || { tail -20 "$D/dsi_ana.log"; echo "$A: DSI Studio wrote only $n of 8 matrices"; exit 1; }
    echo "$(sha_of "$A") $DSI_TAG" > "$OUT/dsistudio/$A.done"
  done
  cp "$D/dsi_ana.log" "$OUT/dsistudio/dsi_ana_$(date +%Y%m%d_%H%M%S).log"
fi

# ---------- 3. MRtrix ----------
if [ ${#NEED_MR[@]} -gt 0 ]; then
  L=$TMP/mr.tck
  if [ ! -s "$L" ]; then
    log "copying the tck to local disk"
    case "$TCK" in *.gz) gzip -dc "$TCK" > "$L.part" && mv "$L.part" "$L" ;; *) cp "$TCK" "$L.part" && mv "$L.part" "$L" ;; esac   # derivatives copy is gzipped
  fi
  python - "$L" "$SIFT" <<'PY'
import re
import sys
tck, w = sys.argv[1:3]
n_tck = None
with open(tck, "rb") as f:                      # header line "count: N"
    for line in f:
        s = line.decode("latin-1").strip()
        if s.startswith("count:"):
            n_tck = int(s.split(":")[1]); break
        if s == "END":
            break
n_w = sum(len([x for x in re.split(r"[,\s]+", l.strip()) if x]) for l in open(w) if not l.startswith("#"))   # QSIRecon writes the weights comma-separated
if n_tck != n_w:
    sys.exit(f"{n_tck} streamlines but {n_w} SIFT2 weights: the tck and the weights are not from the same run")
print(f"tck and SIFT2 weights match: {n_tck} streamlines")
PY
  for A in "${NEED_MR[@]}"; do
    AT=$OUT/atlases/${A}_desc-mrtrix_dseg.nii.gz; R=$OUT/mrtrix/raw
    c2c(){ local m=$1; shift
      [ -s "$R/${A}__$m.csv" ] && return 0
      tck2connectome "$L" "$AT" "$R/.${A}__$m.csv" -assignment_radial_search 2 -symmetric "$@" -nthreads "$NT" -quiet -force
      mv "$R/.${A}__$m.csv" "$R/${A}__$m.csv"; }
    c2c radius2_count                 -stat_edge sum
    c2c sift_radius2_count            -stat_edge sum -tck_weights_in "$SIFT"
    c2c sift_invnodevol_radius2_count -stat_edge sum -scale_invnodevol -tck_weights_in "$SIFT"
    c2c radius2_meanlength            -stat_edge mean -scale_length
    sha_of "$A" > "$OUT/mrtrix/$A.done"
    log "MRtrix $A done"
  done
fi

# ---------- 4. one .mat per pipeline + QC table ----------
python "$HERE/collect_sc.py" "$CAT" "$OUT" "$SUB" "$SES" "$DO_DSI" "$DO_MR" "$TCK" "$SIFT" "$MASK"
log "sub-$SUB ses-$SES finished"

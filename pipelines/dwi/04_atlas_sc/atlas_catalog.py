#!/usr/bin/env python
"""Scan an atlas folder (top level only, *.nii / *.nii.gz; subfolders are ignored) and write the atlas catalog.
Run inside the QSIRecon container (needs nibabel).
Usage: atlas_catalog.py <ATLAS_DIR> <OUT_TSV> [--exclude=GLOB[,GLOB...]] [--labels-from=DIR]
  --exclude      file-name patterns to skip (e.g. the official Tian 2009c files, which differ from the fMRI ones)
  --labels-from  folder with the NLin6 files used by the fMRI pipeline. The node list of each atlas is then taken
                 from its NLin6 source, so the SC has exactly the nodes and node order of the FC. Labels lost in the
                 conversion to 2009c (tiny regions) stay in the node list and get empty rows and columns.

One row per atlas:
  name     fMRI name (so SC and FC match). Files in the 2009c folder are matched to their NLin6 source by removing
           the "fromNLin6_" prefix and the "_space-MNI152NLin2009cAsym_res-2" suffix. Other files are named after
           their file name.
  file     Full path of the atlas image.
  space    Template space. File names containing MNI152NLin2009cAsym are treated as 2009c; everything else
           defaults to MNI152NLin6Asym, as in the fMRI pipeline (override with env ATLAS_SPACE_DEFAULT).
  sha256   Checksum of the file. If an atlas file changes, sc_scan.sh recomputes that atlas.
  n_labels Number of nodes.
  labels   Node order: label values in ascending order (same as the fMRI FC; AAL116 node 1 = 2001).
"""
import fnmatch
import glob
import hashlib
import os
import re
import sys

import nibabel as nib
import numpy as np

# Same names as the fMRI pipeline (13 atlases since 2026-10-26)
# ($GROUP_HOME/fmriprep_nilearn_HPC_pipeline/02_denoise_roi_fc/denoise_roi_fc.py, plus Power264 and Tian S2-S4).
FMRI_NAMES = {
    "Schaefer2018_100Parcels_7Networks_order_plusSubcort_FSLMNI152_2mm.nii": "Schaefer100PlusSubcort35",
    "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S1_MNI152NLin6Asym_2mm.nii.gz": "Schaefer100PlusSubcortTian16",
    "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S2_MNI152NLin6Asym_2mm.nii.gz": "Schaefer100PlusSubcortTian32",   # added 2026-10-26
    "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S3_MNI152NLin6Asym_2mm.nii.gz": "Schaefer100PlusSubcortTian50",   # added 2026-10-26
    "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S4_MNI152NLin6Asym_2mm.nii.gz": "Schaefer100PlusSubcortTian54",   # added 2026-10-26
    "Schaefer2018_200Parcels_7Networks_order_FSLMNI152_2mm.nii.gz": "Schaefer200",
    "Schaefer2018_300Parcels_7Networks_order_FSLMNI152_2mm.nii.gz": "Schaefer300",
    "Schaefer2018_400Parcels_7Networks_order_FSLMNI152_2mm.nii.gz": "Schaefer400",
    "Gordon333_2mm.nii.gz": "Gordon333",
    "Shen268_2mm.nii.gz": "Shen268",
    "AAL116_2mm.nii.gz": "AAL116",
    "AAL3v1_2mm.nii.gz": "AAL3v1",
    "Power264_4mmSpheres.nii.gz": "Power264",
}
DEFAULT_SPACE = os.environ.get("ATLAS_SPACE_DEFAULT", "MNI152NLin6Asym")
stem = lambda base: re.sub(r"\.nii(\.gz)?$", "", base)
FMRI_BY_STEM = {stem(k): v for k, v in FMRI_NAMES.items()}


def source_stem(base):
    """NLin6 source stem of a file: drop the fromNLin6_ prefix and the 2009c suffix of converted files."""
    s = stem(base)
    s = re.sub(r"^fromNLin6_", "", s)
    return re.sub(r"_space-MNI152NLin2009cAsym_res-\d+$", "", s)


def name_from_file(base):
    s = source_stem(base)
    if s in FMRI_BY_STEM:
        return FMRI_BY_STEM[s]
    name = re.sub(r"[^A-Za-z0-9]+", "_", stem(base)).strip("_")
    if not name or not name[0].isalpha():
        name = "atlas_" + name
    return name[:60]          # MATLAB struct field names are limited to 63 characters


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def label_values(path):
    d = np.asanyarray(nib.load(path).dataobj)
    vals = np.unique(d[d != 0])
    if vals.size == 0:
        sys.exit(f"{os.path.basename(path)} has no non-zero labels")
    if np.any(np.abs(vals - np.round(vals)) > 1e-3):
        sys.exit(f"{os.path.basename(path)} has non-integer values; not a parcellation")
    labels = sorted(set(int(round(v)) for v in vals))
    if labels[0] < 0:
        sys.exit(f"{os.path.basename(path)} has negative labels")
    return labels


atlas_dir, out_tsv = sys.argv[1:3]
opts = dict(a[2:].split("=", 1) for a in sys.argv[3:] if a.startswith("--") and "=" in a)
excludes = [p for p in opts.get("exclude", "").split(",") if p]
labels_from = opts.get("labels-from", "")
sources = {}
if labels_from:
    sources = {stem(os.path.basename(f)): f for f in glob.glob(os.path.join(labels_from, "*.nii*")) if os.path.isfile(f)}

files = sorted(f for f in glob.glob(os.path.join(atlas_dir, "*.nii*")) if os.path.isfile(f) and re.search(r"\.nii(\.gz)?$", f)
               and not any(fnmatch.fnmatch(os.path.basename(f), p) for p in excludes))
if not files:
    sys.exit(f"no .nii / .nii.gz atlas found in {atlas_dir}")
rows, seen = [], {}
for f in files:
    base = os.path.basename(f)
    name = name_from_file(base)
    if name in seen:
        sys.exit(f"two atlases map to the same name {name}: {seen[name]} and {base}; exclude or rename one of them")
    seen[name] = base
    labels = label_values(f)
    src = sources.get(source_stem(base))
    note = ""
    if src:
        src_labels = label_values(src)
        extra = sorted(set(labels) - set(src_labels))
        if extra:
            sys.exit(f"{base} has labels that are not in its NLin6 source {os.path.basename(src)}: {extra[:5]}")
        lost = sorted(set(src_labels) - set(labels))
        labels = src_labels
        note = f"  (nodes from {os.path.basename(src)}" + (f"; empty after conversion: {lost})" if lost else ")")
    elif labels_from:
        note = "  (no NLin6 source found: nodes from this file)"
    space = "MNI152NLin2009cAsym" if "MNI152NLin2009cAsym" in base else DEFAULT_SPACE
    rows.append((name, f, space, sha256(f), len(labels), ",".join(map(str, labels)), note))

tmp = out_tsv + ".tmp"
with open(tmp, "w") as fo:
    fo.write("name\tfile\tspace\tsha256\tn_labels\tlabels\n")
    for r in rows:
        fo.write("\t".join(map(str, r[:6])) + "\n")
os.replace(tmp, out_tsv)
for r in rows:
    print(f"{r[0]:30s} {r[4]:4d} nodes  {r[2]:20s} {os.path.basename(r[1])}{r[6]}")
print(f"{len(rows)} atlases -> {out_tsv}")

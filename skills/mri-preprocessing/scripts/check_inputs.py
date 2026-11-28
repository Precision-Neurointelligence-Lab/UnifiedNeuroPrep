#!/usr/bin/env python3
"""Check fMRIPrep outputs (your own or someone else's) before atlas ROI/FC extraction. Reads headers, JSON and TSV.

usage: check_inputs.py <fmriprep_dir> [--atlas-dir DIR] [--space MNI152NLin6Asym_res-2] [--gzip-test] [--report out.tsv]
  --atlas-dir  folder of the atlas images the FC step will use; default: $UNIFIEDNEUROPREP_HOME/assets/Parcellation
               (the 13 bundled MNI152NLin6Asym 2 mm atlases of UnifiedNeuroPrep)

Per *_desc-preproc_bold.nii.gz it checks:
  space      file name has space-<--space> (the template and resolution the atlases are drawn in)
  grid       3D shape and affine equal to an atlas grid up to an axis flip (no real interpolation needed)
  tr         header TR == RepetitionTime in the derivative JSON (a band-pass that reads the header TR filters the
             wrong band when they differ; use the JSON value)
  confounds  *_desc-confounds_timeseries.tsv exists and has one row per volume
  gzip       (--gzip-test) the .nii.gz decompresses completely (truncated files exist at some sources)
Light per file, but thousands of runs take a while: on a shared cluster run it inside a job.
Requires nibabel and numpy.
"""
import argparse
import gzip
import json
import os
import sys
import zlib
from pathlib import Path

import nibabel as nib
import numpy as np

SUFFIX = "_desc-preproc_bold.nii.gz"


def atlas_grids(atlas_dir):
    grids = []
    for f in sorted(atlas_dir.glob("*.nii*")):
        img = nib.load(str(f))
        grids.append((f.name, img.shape[:3], img.affine))
    return grids


def same_space(shape, affine, grids):
    """True if the BOLD grid equals some atlas grid exactly or up to flipped axes (same voxel centres)."""
    if any(tuple(shape) == tuple(g) and np.allclose(affine, aff) for _, g, aff in grids):
        return "identical"
    for _, gshape, gaff in grids:
        if tuple(shape) != tuple(gshape):
            continue
        # flipped axis: column sign differs and the origin moves to the other end of that axis
        flipped = gaff.copy()
        for ax in range(3):
            if np.sign(affine[ax, ax]) != np.sign(gaff[ax, ax]):
                flipped[:3, ax] = -flipped[:3, ax]
                flipped[:3, 3] = flipped[:3, 3] - flipped[:3, ax] * (gshape[ax] - 1)
        if np.allclose(affine, flipped):
            return "flipped"
    return None


def gzip_ok(path):
    try:
        with gzip.open(path, "rb") as fh:
            while fh.read(1 << 24):
                pass
        return True
    except (OSError, EOFError, zlib.error):
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("fmriprep_dir", type=Path)
    default_atlas = Path(os.environ.get("UNIFIEDNEUROPREP_HOME", ".")) / "assets" / "Parcellation"
    ap.add_argument("--atlas-dir", type=Path, default=default_atlas)
    ap.add_argument("--space", default="MNI152NLin6Asym_res-2", help="space-<..> entity value expected in BOLD names")
    ap.add_argument("--gzip-test", action="store_true")
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()

    if not a.atlas_dir.is_dir():
        sys.exit(f"atlas folder not found: {a.atlas_dir} (give --atlas-dir or set UNIFIEDNEUROPREP_HOME)")
    grids = atlas_grids(a.atlas_dir)
    bolds = sorted(a.fmriprep_dir.rglob(f"*{SUFFIX}"))
    if not bolds:
        sys.exit(f"no *{SUFFIX} under {a.fmriprep_dir}")
    rows, counts = [], {}
    for b in bolds:
        problems = []
        if f"space-{a.space}_" not in b.name:
            problems.append("space")
        img = nib.load(str(b))
        if len(img.shape) != 4:
            problems.append("not4d")
        grid = same_space(img.shape[:3], img.affine, grids)
        if grid is None:
            problems.append("grid")
        tr_hdr = float(img.header.get_zooms()[3]) if len(img.header.get_zooms()) > 3 else float("nan")
        js = Path(str(b).replace(".nii.gz", ".json"))
        tr_json = json.loads(js.read_text()).get("RepetitionTime") if js.exists() else None
        if tr_json is None or not np.isclose(tr_hdr, float(tr_json), atol=1e-3):
            problems.append("tr")
        conf = Path(str(b).split("_space-")[0] + "_desc-confounds_timeseries.tsv")
        nvol = img.shape[3] if len(img.shape) == 4 else 0
        nrow = sum(1 for _ in open(conf)) - 1 if conf.exists() else -1
        if nrow != nvol:
            problems.append("confounds")
        if a.gzip_test and not gzip_ok(b):
            problems.append("gzip")
        for p in problems or ["ok"]:
            counts[p] = counts.get(p, 0) + 1
        rows.append((str(b.relative_to(a.fmriprep_dir)), nvol, tr_hdr, tr_json, grid, ",".join(problems) or "ok"))

    print(f"{len(bolds)} runs checked; counts: {counts}")
    bad = [r for r in rows if r[-1] != "ok"]
    for r in bad[:20]:
        print("PROBLEM", *r, sep="\t")
    if len(bad) > 20:
        print(f"... {len(bad) - 20} more")
    if a.report:
        with open(a.report, "w") as fh:
            fh.write("run\tn_volumes\ttr_header\ttr_json\tgrid_vs_atlas\tproblems\n")
            fh.writelines("\t".join(map(str, r)) + "\n" for r in rows)
        print(f"report -> {a.report}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

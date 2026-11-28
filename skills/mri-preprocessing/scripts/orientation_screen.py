#!/usr/bin/env python3
"""Content-based orientation screen of a BIDS tree (T1w and mean BOLD; references/operational-notes.md, "Wrong orientation").

Each image is placed in world space with its own header, its intensity-weighted centre of mass is moved onto the
template's, and it is compared (Pearson r inside the template head mask) with the MNI template at 4 mm - once as is
and once for every one of the 24 proper axis rotations about the centre of mass. A header that matches the anatomy
gives the best r for the identity; a swapped or turned header gives a clearly better r for another rotation.
Left-right mirroring is NOT detectable this way (the template is nearly symmetric).
It is a FILTER, not a decision: field of view (neck included, large FOV) and head tilt give margins up to ~0.15 on
correct images. Sort by margin, look at the largest ones in RAS display, fix confirmed ones with
scripts/fix_t1w_orientation.py against the same subject's correctly oriented T1w.
Template: e.g. TemplateFlow tpl-MNI152NLin2009cAsym_res-02_T1w.nii.gz (2 mm; it is downsampled to 4 mm).
Run it as a batch job, not interactively (about 1-2 s per image); split big datasets with --part i/n and concatenate the TSVs.

Usage: python3 scripts/orientation_screen.py <bids_dir> <out_tsv> <template_T1w> [--part i/n]
"""
import argparse
import glob
import itertools
import os

import nibabel as nib
import numpy as np
from scipy import ndimage


def rotations():
    out = []
    for p in itertools.permutations(range(3)):
        for s in itertools.product((1, -1), repeat=3):
            m = np.zeros((3, 3))
            for i in range(3):
                m[i, p[i]] = s[i]
            if np.isclose(np.linalg.det(m), 1):
                out.append(m)
    return out  # 24, identity first after sort below


def com_world(data, aff):
    thr = np.percentile(data[data > 0], 50) if (data > 0).any() else 0
    w = np.where(data > thr, data, 0)
    c = np.array(ndimage.center_of_mass(w))
    return aff[:3, :3] @ c + aff[:3, 3]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("view")
    ap.add_argument("out")
    ap.add_argument("template")
    ap.add_argument("--part", default="0/1")
    a = ap.parse_args()
    i_part, n_part = map(int, a.part.split("/"))

    t = nib.load(a.template)
    td = t.get_fdata()
    td = ndimage.zoom(td, 0.5, order=1)                      # 2 mm -> 4 mm
    taff = t.affine.copy()
    taff[:3, :3] *= 2
    mask = td > np.percentile(td, 60)
    tc = com_world(td, taff)
    ijk = np.array(np.nonzero(mask)).T
    tworld = (taff[:3, :3] @ ijk.T).T + taff[:3, 3]           # world coords of template mask voxels
    tval = td[mask]
    tval = (tval - tval.mean()) / tval.std()
    R = rotations()
    R.sort(key=lambda m: -np.trace(m))                        # identity first

    files = sorted(glob.glob(f"{a.view}/sub-*/ses-*/anat/*_T1w.nii.gz") +
                   glob.glob(f"{a.view}/sub-*/ses-*/func/*_bold.nii.gz"))[i_part::n_part]
    with open(a.out, "w") as f:
        f.write("file\tmodality\taxcodes\tr_identity\tr_best\tbest_rotation\tmargin\n")
        for fn in files:
            im = nib.load(fn)
            if im.ndim == 4:
                d = np.asarray(im.dataobj[..., : min(10, im.shape[3])], dtype=np.float32).mean(axis=3)
                mod = "bold"
            else:
                d = np.asarray(im.dataobj, dtype=np.float32)
                mod = "T1w"
            aff = im.affine
            step = 2 if mod == "T1w" and min(im.header.get_zooms()[:3]) < 2 else 1
            if step == 2:
                d = d[::2, ::2, ::2]
                aff = aff.copy()
                aff[:3, :3] *= 2
            c = com_world(d, aff)
            inv = np.linalg.inv(aff)
            rs = []
            for m in R:
                # template world point x -> image world point c + m^T (x - tc)
                w = (m.T @ (tworld - tc).T).T + c
                v = (inv[:3, :3] @ w.T).T + inv[:3, 3]
                s = ndimage.map_coordinates(d, v.T, order=1, mode="constant", cval=0)
                rs.append(float(np.corrcoef(s, tval)[0, 1]) if s.std() > 0 else -1.0)
            rs = np.array(rs)
            b = int(np.argmax(rs))
            f.write(f"{os.path.relpath(fn, a.view)}\t{mod}\t{''.join(nib.aff2axcodes(im.affine))}\t{rs[0]:.3f}\t"
                    f"{rs[b]:.3f}\t{b}\t{rs[b] - rs[0]:.3f}\n")
            f.flush()


if __name__ == "__main__":
    main()

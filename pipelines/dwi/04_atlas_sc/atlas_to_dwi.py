#!/usr/bin/env python
"""Registered atlas (already on the subject's DWI grid, original label values) -> the inputs DSI Studio and MRtrix
need, plus QC. Run inside the QSIRecon container.
Usage: atlas_to_dwi.py <warped.nii.gz> <labels, comma-separated> <brain_mask.nii.gz> <out_prefix> [labstyle.nii.gz]
Writes:
  <out_prefix>_dseg.nii.gz              original label values (int32), for DSI Studio
  <out_prefix>_dseg.txt                 "value<TAB>v<value>" per line; DSI Studio reads region names from it
                                        (same layout as QSIRecon's _dseg.txt)
  <out_prefix>_desc-mrtrix_dseg.nii.gz  labels renumbered 1..N in catalog order, for tck2connectome
                                        (the QSIRecon 26.0.1 fix for bug #399)
  <out_prefix>_qc.json                  nodes present, missing labels, voxels per node, fraction inside the brain mask
labstyle (optional) = the same atlas registered the way the old lab script does it (without the NLin6 -> 2009c
step). Used only to measure the misplacement: per-node Dice and centroid shift (mm) go into qc.json.
"""
import json
import sys

import nibabel as nib
import numpy as np

warped, labels_s, mask_f, prefix = sys.argv[1:5]
labstyle = sys.argv[5] if len(sys.argv) > 5 else ""
labels = np.array([int(x) for x in labels_s.split(",")])
img = nib.load(warped)
d = np.rint(np.asanyarray(img.dataobj)).astype(np.int64)
mask = np.asanyarray(nib.load(mask_f).dataobj) > 0
if mask.shape != d.shape:
    sys.exit(f"atlas {d.shape} and brain mask {mask.shape} are not on the same grid")

known = np.isin(d, labels)
if np.any((d != 0) & ~known):
    bad = np.unique(d[(d != 0) & ~known])[:5]
    sys.exit(f"labels not in the atlas appeared after registration: {bad.tolist()} (wrong interpolation?)")

hdr = img.header.copy()
hdr.set_data_dtype(np.int32)
nib.save(nib.Nifti1Image(d.astype(np.int32), img.affine, hdr), f"{prefix}_dseg.nii.gz")
with open(f"{prefix}_dseg.txt", "w") as fo:
    for v in labels:
        fo.write(f"{v}\tv{v}\n")

lut = np.zeros(int(labels.max()) + 1, dtype=np.int32)
lut[labels] = np.arange(1, len(labels) + 1)
nib.save(nib.Nifti1Image(lut[d].astype(np.int32), img.affine, hdr), f"{prefix}_desc-mrtrix_dseg.nii.gz")

vox = np.bincount(d[d > 0].ravel(), minlength=int(labels.max()) + 1)[labels]
qc = dict(n_labels=int(len(labels)), n_present=int((vox > 0).sum()),
          missing_labels=[int(v) for v in labels[vox == 0]],
          node_voxels=[int(x) for x in vox],
          frac_atlas_in_brainmask=float(mask[d > 0].mean()) if (d > 0).any() else float("nan"),
          voxel_mm=[float(x) for x in img.header.get_zooms()[:3]])

if labstyle:
    L = np.rint(np.asanyarray(nib.load(labstyle).dataobj)).astype(np.int64)
    aff = img.affine
    dice, shift = [], []
    for v in labels:
        a, b = d == v, L == v
        if a.sum() == 0 or b.sum() == 0:
            continue
        dice.append(2 * (a & b).sum() / (a.sum() + b.sum()))
        ca = nib.affines.apply_affine(aff, np.argwhere(a).mean(0))
        cb = nib.affines.apply_affine(aff, np.argwhere(b).mean(0))
        shift.append(float(np.linalg.norm(ca - cb)))
    qc["labstyle"] = dict(n_compared=len(dice), dice_median=float(np.median(dice)), dice_mean=float(np.mean(dice)),
                          shift_mm_median=float(np.median(shift)), shift_mm_p90=float(np.percentile(shift, 90)),
                          shift_mm_max=float(np.max(shift)),
                          frac_labstyle_in_brainmask=float(mask[L > 0].mean()) if (L > 0).any() else float("nan"))
json.dump(qc, open(f"{prefix}_qc.json", "w"), indent=1)
msg = (f"{prefix.split('/')[-1]}: {qc['n_present']}/{qc['n_labels']} nodes on the DWI grid, "
       f"{100 * qc['frac_atlas_in_brainmask']:.1f}% of atlas voxels inside the brain mask")
if labstyle:
    s = qc["labstyle"]
    msg += (f"; old lab method vs correct: median Dice {s['dice_median']:.2f}, "
            f"median centroid shift {s['shift_mm_median']:.1f} mm (90th percentile {s['shift_mm_p90']:.1f} mm)")
print(msg)

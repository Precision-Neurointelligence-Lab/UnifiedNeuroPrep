#!/usr/bin/env python3
"""WMH volume, lesion count and optional regional volumes from a binary WMH mask in native FLAIR space, with the
grid and coverage checks a reviewer needs. Needs numpy, nibabel and scipy.

usage: wmh_stats.py --mask wmh_mask.nii.gz --flair flair.nii.gz [--connectivity 6|18|26]
                    [--atlas NAME=atlas_in_flair_space.nii.gz ...] [--out stats.json]

- The mask must be on the FLAIR grid (same shape and affine within 1e-3); otherwise it stops: never resample a lesion
  mask to compute its volume.
- Volume = voxel count x voxel volume (ml). An empty mask is reported (CHECK), not an error.
- Lesion count = connected components with the chosen connectivity. LST-AI 1.1.0's Num_Lesions uses scipy's default
  structure = 6-connectivity (face neighbours); edge- or corner-touching voxels count as separate lesions. Use one
  connectivity for every tool before pooling counts.
- Atlases (integer labels, already on the FLAIR grid): per-label WMH volume, plus the WMH volume outside every label
  (`uncovered_ml`, `uncovered_percent`). Region volumes summing to less than the total is a coverage question, not an
  error; more than 5 % uncovered is a review trigger.
- WMH above 200 ml is a review trigger (CHECK), as is an empty mask.
"""
from __future__ import annotations

import argparse
import json
import sys

import nibabel as nib
import numpy as np
from scipy import ndimage

STRUCTURES = {6: 1, 18: 2, 26: 3}


def load(path: str):
    image = nib.load(path)
    return image, np.asanyarray(image.dataobj)


def same_grid(a, b) -> bool:
    return a.shape[:3] == b.shape[:3] and np.allclose(a.affine, b.affine, atol=1e-3)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mask", required=True)
    parser.add_argument("--flair", required=True)
    parser.add_argument("--connectivity", type=int, choices=sorted(STRUCTURES), default=6)
    parser.add_argument("--atlas", action="append", default=[], metavar="NAME=PATH")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    mask_img, mask_data = load(args.mask)
    flair_img = nib.load(args.flair)
    if not same_grid(mask_img, flair_img):
        sys.exit("ERROR: the WMH mask is not on the FLAIR grid (shape or affine differs)")
    if mask_data.ndim != 3:
        sys.exit("ERROR: the WMH mask must be 3D")
    mask = mask_data > 0
    voxel_ml = float(np.prod(mask_img.header.get_zooms()[:3])) / 1000.0
    structure = ndimage.generate_binary_structure(3, STRUCTURES[args.connectivity])
    _, lesions = ndimage.label(mask, structure=structure)
    total_ml = float(mask.sum()) * voxel_ml
    result = {"mask": args.mask, "voxel_ml": voxel_ml, "lesion_voxels": int(mask.sum()),
              "lesion_volume_ml": round(total_ml, 4), "lesion_count": int(lesions),
              "connectivity": args.connectivity, "empty_mask": not mask.any(), "review": []}
    if not mask.any():
        result["review"].append("CHECK empty WMH mask")
    if total_ml > 200:
        result["review"].append("CHECK WMH above 200 ml")
    result["regions"] = {}
    for item in args.atlas:
        name, _, path = item.partition("=")
        atlas_img, atlas_data = load(path)
        if not same_grid(atlas_img, flair_img):
            sys.exit(f"ERROR: atlas {name} is not on the FLAIR grid")
        labels = np.rint(atlas_data).astype(np.int64)
        inside = labels[mask]
        volumes = {str(int(v)): round(float(n) * voxel_ml, 4)
                   for v, n in zip(*np.unique(inside[inside > 0], return_counts=True))}
        uncovered = float((inside <= 0).sum()) * voxel_ml
        share = 100.0 * uncovered / total_ml if total_ml else 0.0
        result["regions"][name] = {"volume_ml": volumes, "uncovered_ml": round(uncovered, 4),
                                   "uncovered_percent": round(share, 2)}
        if share > 5:
            result["review"].append(f"CHECK {share:.1f} % of the WMH outside atlas {name}")
    text = json.dumps(result, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as stream:
            stream.write(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

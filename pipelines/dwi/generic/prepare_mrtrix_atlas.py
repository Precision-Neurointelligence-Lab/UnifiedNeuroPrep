#!/usr/bin/env python3
"""Validate a DWI-space atlas and renumber its regions for MRtrix."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import nibabel as nib
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas", type=Path, required=True)
    parser.add_argument("--mask", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--labels-file", type=Path)
    args = parser.parse_args()
    atlas = nib.load(args.atlas)
    mask = nib.load(args.mask)
    if atlas.shape[:3] != mask.shape[:3] or not np.allclose(atlas.affine, mask.affine, atol=1e-3):
        raise ValueError("atlas and DWI brain mask are not on the same grid")
    raw = np.asanyarray(atlas.dataobj)
    if not np.isfinite(raw).all() or not np.array_equal(raw, np.rint(raw)) or (raw < 0).any():
        raise ValueError("atlas must have finite nonnegative integer labels")
    labels = (json.loads(args.labels_file.read_text(encoding="utf-8"))["labels"]
              if args.labels_file else sorted(int(v) for v in np.unique(raw) if v > 0))
    if labels != sorted(set(labels)) or any(not isinstance(value, int) or value <= 0 for value in labels):
        raise ValueError("expected atlas labels must be sorted unique positive integers")
    if not set(int(v) for v in np.unique(raw) if v > 0).issubset(labels):
        raise ValueError("registered atlas contains labels outside the expected node list")
    if len(labels) < 2:
        raise ValueError("atlas has fewer than two regions")
    data = np.zeros(raw.shape, dtype=np.int32)
    brain = np.asanyarray(mask.dataobj) > 0
    coverage = []
    for new, original in enumerate(labels, 1):
        region = raw == original
        data[region] = new
        voxels = np.count_nonzero(region)
        coverage.append(float(np.count_nonzero(region & brain) / voxels) if voxels else 0.0)
    header = atlas.header.copy()
    header.set_data_dtype(np.int32)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    image = args.out.with_name(args.out.name + ".part.nii.gz")
    nib.save(nib.Nifti1Image(data, atlas.affine, header), image)
    image.replace(args.out)
    detail = {"labels": labels, "coverage": coverage,
              "nodes_without_dwi": [i + 1 for i, fraction in enumerate(coverage) if fraction < .10]}
    args.out.with_suffix(".json").write_text(json.dumps(detail, indent=2) + "\n")


if __name__ == "__main__":
    main()

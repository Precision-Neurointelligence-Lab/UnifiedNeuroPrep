#!/usr/bin/env python3
"""Register one MNI2009c label image to a QSIPrep DWI reference with ANTs."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

import nibabel as nib
import numpy as np


def labels_in(path: Path) -> list[int]:
    values = np.asanyarray(nib.load(path).dataobj)
    if not np.isfinite(values).all() or not np.array_equal(values, np.rint(values)) or (values < 0).any():
        raise ValueError(f"atlas has non-finite or non-integer labels: {path}")
    labels = sorted(int(value) for value in np.unique(values) if value > 0)
    if len(labels) < 2:
        raise ValueError(f"atlas has fewer than two regions: {path}")
    return labels


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("atlas", "reference", "mask", "transform", "out"):
        parser.add_argument("--" + field, required=True, type=Path)
    parser.add_argument("--source-labels", type=Path)
    args = parser.parse_args()
    expected = labels_in(args.source_labels or args.atlas)
    source = labels_in(args.atlas)
    if not set(source).issubset(expected):
        raise ValueError("template labels are not contained in the original atlas labels")
    from qsirecon.interfaces.utils import ConformAtlas
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="atlas_", dir=args.out.parent) as temporary:
        work = Path(temporary)
        previous = Path.cwd()
        try:
            os.chdir(work)
            conformed = ConformAtlas(in_file=str(args.atlas.resolve()), orientation="LPS").run().outputs.out_file
        finally:
            os.chdir(previous)
        warped = work / "registered.nii.gz"
        subprocess.run(["antsApplyTransforms", "-d", "3", "-i", str(conformed),
                        "-r", str(args.reference), "-o", str(warped), "-n", "MultiLabel",
                        "-t", str(args.transform)], check=True)
        atlas = nib.load(warped)
        mask = nib.load(args.mask)
        if atlas.shape[:3] != mask.shape[:3] or not np.allclose(atlas.affine, mask.affine, atol=1e-3):
            raise ValueError("registered atlas and DWI mask are not on the same grid")
        sampled = np.asanyarray(atlas.dataobj)
        if not np.isfinite(sampled).all() or not np.array_equal(sampled, np.rint(sampled)):
            raise ValueError("registration produced non-finite or interpolated atlas labels")
        values = sampled.astype(np.int32)
        if not set(np.unique(values)).issubset({0, *expected}):
            raise ValueError("registration introduced unknown atlas labels")
        if not np.any(values > 0):
            raise ValueError("registered atlas has no regions in the DWI field of view")
        header = atlas.header.copy()
        header.set_data_dtype(np.int32)
        pending = args.out.with_name(args.out.name + ".part.nii.gz")
        nib.save(nib.Nifti1Image(values, atlas.affine, header), pending)
        pending.replace(args.out)
        inside = np.asanyarray(mask.dataobj) > 0
        coverage = {}
        for label in expected:
            region = values == label
            coverage[str(label)] = float(np.count_nonzero(region & inside) / np.count_nonzero(region)) if region.any() else 0.0
        sidecar = args.out.with_suffix(".labels.json")
        sidecar.write_text(json.dumps({"labels": expected, "coverage": coverage,
                                       "missing_labels": [label for label in expected if coverage[str(label)] < .10]},
                                      indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

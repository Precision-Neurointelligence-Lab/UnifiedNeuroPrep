#!/usr/bin/env python3
"""Export validated FreeSurfer brain volumes as NIfTI beside structural tables."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import nibabel as nib
import numpy as np


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--derivatives", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--session", default="", help="only the FreeSurfer subject of this visit run")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    fs = args.derivatives / "sourcedata" / "freesurfer"
    tag = f"{args.subject}_{args.session}" if args.session else args.subject
    if args.session:
        subjects = [fs / tag] if (fs / tag).is_dir() else []
    else:
        subjects = sorted(path for path in fs.glob(args.subject + "*") if path.is_dir() and
                          (path.name == args.subject or path.name.startswith(args.subject + "_ses-")))
    if not subjects:
        raise ValueError(f"no FreeSurfer subject for {tag}")
    args.out.mkdir(parents=True, exist_ok=True)
    products = []
    for subject in subjects:
        source = subject / "mri" / "brain.mgz"
        if not source.is_file():
            raise ValueError(f"missing FreeSurfer brain image: {source}")
        image = nib.load(source)
        data = np.asanyarray(image.dataobj)
        if data.ndim != 3 or not np.isfinite(data).all() or not (data > 0).any():
            raise ValueError(f"invalid FreeSurfer brain image: {source}")
        target = args.out / f"{subject.name}_space-fsnative_desc-brain_T1w.nii.gz"
        pending = target.with_name(target.name + ".part.nii.gz")
        nib.save(nib.Nifti1Image(data, image.affine), pending)
        check = nib.load(pending)
        if not np.array_equal(np.asanyarray(check.dataobj), data) or not np.allclose(check.affine, image.affine):
            pending.unlink(missing_ok=True)
            raise ValueError(f"FreeSurfer NIfTI export differs from its source: {source}")
        pending.replace(target)
        products.append({"source": str(source), "image": str(target), "voxels": int(np.count_nonzero(data > 0))})
    (args.out / f"{tag}_smri_images.json").write_text(
        json.dumps({"subject": args.subject, "session": args.session, "products": products}, indent=2) + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()

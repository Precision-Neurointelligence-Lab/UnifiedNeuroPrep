#!/usr/bin/env python3
"""Skull-stripped T1 from fMRIPrep's anatomical outputs, for sessions without FreeSurfer (added 2026-11-01).

usage: t1_from_fmriprep.py --anat-dir <fmriprep/sub-X/ses-Y/anat> --tag sub-X_ses-Y --out <tag>_desc-brain_T1w.nii.gz

The lab's T1 image is FreeSurfer's brain.mgz (conformed 256^3 1 mm LIA grid, white matter normalised to 110, skull
stripped with fMRIPrep's brain mask). When fMRIPrep ran without FreeSurfer (somebody else's output), this builds the
closest equivalent from what fMRIPrep did write, with FreeSurfer's own tools from the fMRIPrep image:
  1. <tag>_desc-preproc_T1w.nii.gz (N4 bias-corrected) -> mri_convert --conform  (same grid and interpolation as orig.mgz)
  2. mri_normalize -g 1 -mprage        FreeSurfer's first-pass intensity normalisation, the step that makes T1.mgz
                                       (white matter -> 110, 0-255); brain.mgz adds a second, aseg-guided pass, which
                                       needs the FreeSurfer segmentation and cannot be reproduced here
  3. x conformed <tag>_desc-brain_mask.nii.gz (nearest neighbour; the same ANTs mask fMRIPrep hands to FreeSurfer)
Output: uint8 NIfTI on the conformed grid (world coordinates = the T1w space, so fMRIPrep's T1w transforms apply
directly) plus <out>.json with the source and the steps. Writes go through a .part file.
Expected difference from brain.mgz on the same data: brain outline nearly identical (FreeSurfer only trims the mask
with aseg), grey levels within a few percent (first-pass vs second-pass normalisation). Measured on one ExampleStudy session,
see docs/LESSONS.md.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import nibabel as nib
import numpy as np


def find_one(anat: Path, tag: str, suffix: str) -> Path:
    hits = sorted(set(p for p in list(anat.glob(f"{tag}_*{suffix}")) + list(anat.glob(f"{tag}{suffix}")) if "_space-" not in p.name))
    if len(hits) != 1:
        raise FileNotFoundError(f"{anat}: {len(hits)} files match *{suffix} (need exactly 1)")
    return hits[0]


def has_fmriprep_anat(anat: Path, tag: str) -> bool:
    try:
        find_one(anat, tag, "_desc-preproc_T1w.nii.gz"); find_one(anat, tag, "_desc-brain_mask.nii.gz")
        return True
    except FileNotFoundError:
        return False


def build(anat: Path, tag: str, out: Path, img: str, fs_license: str, work: str) -> dict:
    t1 = find_one(anat, tag, "_desc-preproc_T1w.nii.gz")
    mask = find_one(anat, tag, "_desc-brain_mask.nii.gz")
    binds = []
    for path in (anat, out.parent, Path(work), Path(fs_license).parent):
        if path.exists():
            binds += ["-B", str(path.resolve())]
    with tempfile.TemporaryDirectory(prefix=f"t1fp_{tag}_", dir=work) as w:
        cmd = (f"mri_convert {t1} {w}/conf.mgz --conform > /dev/null && "
               f"mri_normalize -g 1 -seed 1234 -mprage {w}/conf.mgz {w}/norm.mgz > /dev/null && "
               f"mri_convert {mask} {w}/mask.mgz --conform -rt nearest > /dev/null")
        r = subprocess.run(["apptainer", "exec", "--cleanenv"] + binds + ["-B", w, "--env", f"FS_LICENSE={fs_license}",
                            img, "bash", "-c", cmd], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"FreeSurfer tools failed for {tag}: {r.stderr[-1500:]}")
        norm = nib.load(f"{w}/norm.mgz")
        m = np.asanyarray(nib.load(f"{w}/mask.mgz").dataobj) > 0
        data = np.asanyarray(norm.dataobj).astype(np.float64)
        data[~m] = 0
        data = np.clip(np.rint(data), 0, 255).astype(np.uint8)
        nii = nib.Nifti1Image(data, norm.affine)
        nii.set_data_dtype(np.uint8)
        nii.header.set_xyzt_units("mm", "sec")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name.replace(".nii.gz", ".part.nii.gz"))
    nii.to_filename(str(tmp))
    chk = nib.load(str(tmp))
    if not (np.array_equal(np.asanyarray(chk.dataobj), data) and np.allclose(chk.affine, norm.affine)):
        tmp.unlink()
        raise RuntimeError(f"{tag}: re-read check failed")
    tmp.rename(out)
    info = {"tag": tag, "source": "fmriprep_preproc_T1w", "t1w": str(t1), "brain_mask": str(mask),
            "steps": ["mri_convert --conform", "mri_normalize -g 1 -seed 1234 -mprage (FreeSurfer first-pass, WM=110)",
                      "x brain mask (nearest neighbour)"],
            "note": "FreeSurfer did not run for this session: substitute for brain.mgz; grey levels differ by a few percent from a real brain.mgz",
            "fmriprep_image": img, "n_brain_voxels": int(m.sum())}
    out.with_suffix("").with_suffix(".json").write_text(json.dumps(info, indent=2) + "\n")
    return info


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anat-dir", type=Path, required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--fmriprep-img", default=os.environ.get("FMRIPREP_IMG", str(Path(os.environ["GROUP_HOME"]) / "fmriprep-25.1.3.simg")))
    ap.add_argument("--fs-license", default=os.environ.get("FS_LICENSE", str(Path(os.environ["GROUP_HOME"]) / "FreesurferLicense" / "freesurfer.txt")))
    a = ap.parse_args()
    info = build(a.anat_dir, a.tag, a.out, a.fmriprep_img, a.fs_license, os.environ.get("L_SCRATCH") or tempfile.gettempdir())
    print(f"{a.out}: {info['n_brain_voxels']} brain voxels, source {info['source']}")


if __name__ == "__main__":
    sys.exit(main())

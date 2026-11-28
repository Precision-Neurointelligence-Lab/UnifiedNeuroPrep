#!/usr/bin/env python3
"""Skull-stripped T1 from fMRIPrep's anatomical outputs, for sessions without FreeSurfer (fallback only).

usage: t1_from_fmriprep.py --anat-dir <fmriprep/sub-X/ses-Y/anat> --tag sub-X_ses-Y --out <tag>_desc-brain_T1w.nii.gz
                           [--fmriprep-img IMG] [--fs-license FILE] [--work DIR]

The reference skull-stripped T1 is FreeSurfer's brain.mgz (conformed 256^3 1 mm LIA grid, white matter normalised to
110, skull stripped with fMRIPrep's brain mask). When fMRIPrep ran without FreeSurfer (e.g. someone else's
--fs-no-reconall output) and rerunning with FreeSurfer was declined, this builds the closest equivalent from what
fMRIPrep did write, with FreeSurfer's own tools from the fMRIPrep image (Apptainer .sif/.simg/docker:// or a Docker tag):
  1. <tag>_desc-preproc_T1w.nii.gz (N4 bias-corrected) -> mri_convert --conform  (same grid and interpolation as orig.mgz)
  2. mri_normalize -g 1 -mprage        FreeSurfer's first-pass intensity normalisation, the step that makes T1.mgz
                                       (white matter -> 110, 0-255); brain.mgz adds a second, aseg-guided pass, which
                                       needs the FreeSurfer segmentation and cannot be reproduced here
  3. x conformed <tag>_desc-brain_mask.nii.gz (nearest neighbour; the same ANTs mask fMRIPrep hands to FreeSurfer)
Output: uint8 NIfTI on the conformed grid (world coordinates = the T1w space, so fMRIPrep's T1w transforms apply
directly) plus <out>.json with the source and the steps. Writes go through a .part file.
Expected difference from brain.mgz on the same data: brain outline nearly identical (FreeSurfer only trims the mask
with aseg; outline Dice ~0.95 measured on one session), grey matter ~8 % brighter (first-pass vs second-pass
normalisation). Good enough for MNI images and ROI volumes; no thickness, area or aseg tables. Record which sessions
used it (the .json sidecar says so). Requires nibabel and numpy.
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
    mounts = sorted({str(t1.resolve().parent), str(mask.resolve().parent), str(Path(fs_license).resolve().parent)})
    with tempfile.TemporaryDirectory(prefix=f"t1fp_{tag}_", dir=work) as w:
        cmd = (f"mri_convert {t1.resolve()} {w}/conf.mgz --conform > /dev/null && "
               f"mri_normalize -g 1 -seed 1234 -mprage {w}/conf.mgz {w}/norm.mgz > /dev/null && "
               f"mri_convert {mask.resolve()} {w}/mask.mgz --conform -rt nearest > /dev/null")
        lic = str(Path(fs_license).resolve())
        if img.endswith((".sif", ".simg")) or img.startswith(("docker://", "oras://")):
            run = ["apptainer", "exec", "--cleanenv"] + [x for m in mounts + [w] for x in ("-B", m)] + \
                  ["--env", f"FS_LICENSE={lic}", img, "bash", "-c", cmd]
        else:
            run = ["docker", "run", "--rm", "-u", f"{os.getuid()}:{os.getgid()}"] + \
                  [x for m in mounts + [w] for x in ("-v", f"{m}:{m}")] + \
                  ["-e", f"FS_LICENSE={lic}", "--entrypoint", "bash", img, "-c", cmd]
        r = subprocess.run(run, capture_output=True, text=True)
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
    ap.add_argument("--fmriprep-img", default=os.environ.get("FMRIPREP_IMG"),
                    help="fMRIPrep image with FreeSurfer (default: $FMRIPREP_IMG), e.g. nipreps/fmriprep:25.1.3")
    ap.add_argument("--fs-license", default=os.environ.get("FS_LICENSE"), help="FreeSurfer license (default: $FS_LICENSE)")
    ap.add_argument("--work", default=tempfile.gettempdir(), help="temporary folder (node-local disk is best)")
    a = ap.parse_args()
    if not a.fmriprep_img or not a.fs_license:
        ap.error("give --fmriprep-img and --fs-license (or set FMRIPREP_IMG and FS_LICENSE)")
    info = build(a.anat_dir, a.tag, a.out, a.fmriprep_img, a.fs_license, a.work)
    print(f"{a.out}: {info['n_brain_voxels']} brain voxels, source {info['source']}")


if __name__ == "__main__":
    sys.exit(main())

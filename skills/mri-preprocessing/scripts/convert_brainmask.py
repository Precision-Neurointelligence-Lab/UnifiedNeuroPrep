#!/usr/bin/env python3
"""FreeSurfer volume (default brainmask.mgz; --name brain for brain.mgz) -> NIfTI, one per FreeSurfer subject dir.

usage: convert_brainmask.py <fs_root> <out_dir> [--name brainmask|brain|...]
<fs_root> holds sub-X[_ses-Y]/mri/<name>.mgz (per-session FreeSurfer dirs or a SUBJECTS_DIR, e.g. fMRIPrep's
sourcedata/freesurfer). Output: <out_dir>/<dir name>_desc-<name>_T1w.nii.gz. Existing outputs are skipped.
Voxel data, dtype (uint8) and the vox2ras affine are kept exactly (FreeSurfer conformed 256^3 1 mm, LIA): no
resampling, cropping or normalisation; each file is re-read and compared after writing. Requires nibabel and numpy.
brainmask.mgz = autorecon1 intensities inside the skull-strip mask; brain.mgz = the same voxels with FreeSurfer's final
aseg-guided normalisation (white matter 110). Never mix the two within one analysis.
"""
import argparse, sys
from pathlib import Path
import nibabel as nib
import numpy as np

ap = argparse.ArgumentParser(); ap.add_argument("fs_root", type=Path); ap.add_argument("out_dir", type=Path)
ap.add_argument("--name", default="brainmask", help="mri/<name>.mgz to convert (default brainmask)")
a = ap.parse_args(); a.out_dir.mkdir(parents=True, exist_ok=True)
done = skipped = missing = bad = 0
for d in sorted(p for p in a.fs_root.glob("sub-*") if p.is_dir()):
    src = d / "mri" / f"{a.name}.mgz"
    out = a.out_dir / f"{d.name}_desc-{a.name}_T1w.nii.gz"
    if not src.exists():
        missing += 1; continue
    if out.exists():
        skipped += 1; continue
    mgz = nib.load(str(src)); data = np.asanyarray(mgz.dataobj)
    nii = nib.Nifti1Image(data, mgz.affine); nii.set_data_dtype(data.dtype); nii.header.set_xyzt_units("mm", "sec")
    tmp = out.with_name(out.name + ".part.nii.gz"); nii.to_filename(str(tmp))
    chk = nib.load(str(tmp))
    if np.array_equal(np.asanyarray(chk.dataobj), data) and np.allclose(chk.affine, mgz.affine):
        tmp.rename(out); done += 1
    else:
        tmp.unlink(); bad += 1; print("MISMATCH", src, file=sys.stderr)
print(f"converted {done}, already there {skipped}, no {a.name}.mgz {missing}, mismatches {bad} -> {a.out_dir}")
sys.exit(1 if bad else 0)

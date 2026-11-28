#!/usr/bin/env python3
"""Check the HSVS five-tissue image of one FreeSurfer subject before MRtrix ACT tracking.

Runs inside the QSIRecon image (MRtrix 5ttgen, mrinfo, nibabel). MRtrix 3.0.4 `5ttgen hsvs` can mis-mesh a
tiny structure: a vessel label of a few voxels has turned the whole five-tissue image into a few voxels of CSF,
so tracking would run without a usable anatomical constraint. If the image is not brain-sized, vessel labels
(30, 62) with fewer than 50 voxels are set to 0 in a copy of the subject (those voxels become CSF anyway), the
change is verified voxel by voxel, and the check is repeated. The original FreeSurfer folder is never modified.
Writes a JSON record whose fs_subjects_dir is the folder QSIRecon should read.

With --t1w (a FreeSurfer from an external SUBJECTS_DIR), the folder must first pass the identity and quality check of
pipelines/common/fs_reuse_check.py against this session's T1w (numbers in the record's fs_reuse); otherwise the
check fails without building the five-tissue image.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

VESSEL_LABELS = (30, 62)
MAX_VESSEL_VOXELS = 50
MIN_AXIS_VOXELS = 100


def brain_sized(size: list[int] | None) -> bool:
    return bool(size) and len(size) >= 3 and all(value > MIN_AXIS_VOXELS for value in size[:3])


def five_tt_size(subject: Path, scratch: Path, threads: int) -> list[int] | None:
    """Build the HSVS image in scratch and return its grid size, or None if 5ttgen failed."""
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    image = scratch / "5tt.mif"
    built = subprocess.run(["5ttgen", "hsvs", str(subject), str(image), "-nthreads", str(threads),
                            "-scratch", str(scratch / "s"), "-quiet", "-force"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if built.returncode != 0 or not image.is_file():
        return None
    size = subprocess.run(["mrinfo", str(image), "-size"], capture_output=True, text=True)
    values = [int(value) for value in re.findall(r"\d+", size.stdout)] if size.returncode == 0 else []
    return values or None


def remove_tiny_vessels(source: Path, destination: Path) -> dict:
    """Copy the subject and zero tiny vessel labels in aparc+aseg.mgz and aseg.mgz; verify every voxel."""
    import nibabel as nib
    import numpy as np

    labels = np.asanyarray(nib.load(source / "mri/aparc+aseg.mgz").dataobj)
    tiny = [value for value in VESSEL_LABELS if 0 < int((labels == value).sum()) < MAX_VESSEL_VOXELS]
    if not tiny:
        raise ValueError("the five-tissue image is not brain-sized and there is no tiny vessel label "
                         f"({'/'.join(map(str, VESSEL_LABELS))} with < {MAX_VESSEL_VOXELS} voxels); review it by hand")
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_name(destination.name + ".part")
    shutil.rmtree(pending, ignore_errors=True)
    shutil.copytree(source, pending, symlinks=True)
    changed = {}
    for name in ("aparc+aseg", "aseg"):
        original = nib.load(source / f"mri/{name}.mgz")
        data = np.asanyarray(original.dataobj).copy()
        hit = np.isin(data, tiny)
        data[hit] = 0
        target = pending / f"mri/{name}.mgz"
        target.unlink()
        nib.save(nib.MGHImage(data, original.affine, original.header), target)
        difference = np.asanyarray(nib.load(target).dataobj) != np.asanyarray(original.dataobj)
        if not np.array_equal(difference, hit):
            raise ValueError(f"{name}.mgz: unexpected voxel changes after the vessel-label fix")
        changed[name] = int(hit.sum())
    (pending / ".vessel_patched").write_text(
        f"labels {tiny} set to 0 in aparc+aseg.mgz and aseg.mgz (copy of {source})\n", encoding="utf-8")
    pending.replace(destination)
    return {"labels": tiny, "voxels_changed": changed}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--subject-dir", type=Path, required=True, help="FreeSurfer subject folder")
    parser.add_argument("--fix-root", type=Path, required=True, help="folder for a fixed copy, if one is needed")
    parser.add_argument("--out", type=Path, required=True, help="JSON record")
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--t1w", type=Path, nargs="*", default=[],
                        help="this session's raw T1w: check that the FreeSurfer is usable for it first")
    args = parser.parse_args()
    record = {"subject_dir": str(args.subject_dir), "fixed": False,
              "fs_subjects_dir": str(args.subject_dir.parent)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.t1w:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "common"))
        from fs_reuse_check import check
        record["fs_reuse"] = check(args.subject_dir, args.t1w)
        if record["fs_reuse"]["status"] != "usable":
            record.update(status="failed", error=f"FreeSurfer {args.subject_dir} is not usable for this session: "
                                                 f"{record['fs_reuse']['reason']}")
            args.out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            raise SystemExit(record["error"])
    with tempfile.TemporaryDirectory(prefix="five_tt_", dir=args.out.parent) as temporary:
        scratch = Path(temporary) / "check"
        size = five_tt_size(args.subject_dir, scratch, args.threads)
        record["size"] = size
        if not brain_sized(size):
            fixed = args.fix_root / args.subject_dir.name
            try:
                record["vessel_fix"] = remove_tiny_vessels(args.subject_dir, fixed)
            except ValueError as exc:
                record.update(status="failed", error=str(exc))
            else:
                size = five_tt_size(fixed, scratch, args.threads)
                record.update(size_after_fix=size, fixed=True, fs_subjects_dir=str(args.fix_root))
                if not brain_sized(size):
                    record.update(status="failed", error="five-tissue image still not brain-sized after the fix")
    record.setdefault("status", "complete")
    args.out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if record["status"] != "complete":
        raise SystemExit(record["error"])


if __name__ == "__main__":
    main()

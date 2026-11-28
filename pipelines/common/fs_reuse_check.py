#!/usr/bin/env python3
"""Is a finished FreeSurfer subject folder made elsewhere usable for THIS session?

A FreeSurfer folder from another place (another pipeline, an earlier run, a shared SUBJECTS_DIR) is reused only when

1. identity: its input (mri/rawavg.mgz, else mri/orig/001.mgz) is this session's T1w: the same grid after
   reorientation to RAS (shape, voxel size, affine within AFFINE_MM mm) and a voxelwise correlation >= MIN_CORR (not
   byte-identical: the other pipeline may have given recon-all a conformed or bias-corrected image). A T1w cropped
   or replaced since (e.g. a neck-cropped copy) or the scan of another session is another image;
2. quality: eTIV (stats/aseg.stats EstimatedTotalIntraCranialVol) within ETIV_ML and the Talairach scale
   det(mri/transforms/talairach.xfm)^(1/3) within TALAIRACH_SCALE: a failed Talairach registration gives an
   implausible head size (e.g. eTIV 434 mL). The eTIV lower limit (700 mL) lets 2-year-olds pass.

numpy + nibabel only (run it in a container that has them). With several T1w the folder is usable when one of them
passes the identity check. As a script it prints one JSON record (status usable / not_usable, reason, numbers).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

AFFINE_MM = 1.0
MIN_CORR = 0.95
ETIV_ML = (700.0, 2200.0)
TALAIRACH_SCALE = (0.75, 1.35)


def etiv_ml(stats: Path) -> float | None:
    for line in stats.read_text(encoding="utf-8", errors="replace").splitlines():
        if "EstimatedTotalIntraCranialVol" in line:
            return float(line.split(",")[3]) / 1000.0
    return None


def talairach_scale(xfm: Path) -> float | None:
    import numpy as np
    match = re.search(r"Linear_Transform\s*=\s*([^;]+);", xfm.read_text(encoding="utf-8", errors="replace"))
    if not match:
        return None
    matrix = np.array(match.group(1).split(), float).reshape(3, 4)
    return float(abs(np.linalg.det(matrix[:, :3])) ** (1.0 / 3.0))


def _canonical(path: Path):
    import nibabel as nib
    import numpy as np
    image = nib.as_closest_canonical(nib.load(str(path)))
    data = np.asanyarray(image.dataobj).astype(np.float32)
    while data.ndim > 3 and data.shape[-1] == 1:
        data = data[..., 0]
    return image, data


def identity(fs_input: Path, t1: Path, affine_mm: float = AFFINE_MM, min_corr: float = MIN_CORR
             ) -> tuple[bool, str, dict]:
    """(same image, reason when not, numbers)."""
    import numpy as np
    a, x = _canonical(fs_input)
    b, y = _canonical(t1)
    numbers = {"t1w": t1.name, "fs_input": fs_input.name, "shape_fs": "x".join(map(str, x.shape)),
               "shape_t1w": "x".join(map(str, y.shape)),
               "voxel_fs": "x".join("%.3f" % z for z in a.header.get_zooms()[:3]),
               "voxel_t1w": "x".join("%.3f" % z for z in b.header.get_zooms()[:3])}
    if x.ndim != 3 or y.ndim != 3:
        return False, "not a 3-D image", numbers
    if x.shape != y.shape:
        return False, (f"different image grid (FreeSurfer input {numbers['shape_fs']} vs T1w "
                       f"{numbers['shape_t1w']}: cropped or another image)"), numbers
    voxel = float(np.max(np.abs(np.array(a.header.get_zooms()[:3]) - np.array(b.header.get_zooms()[:3]))))
    # affine difference = largest displacement of a corner of the field of view
    corners = np.array([[i, j, k, 1] for i in (0, x.shape[0] - 1) for j in (0, x.shape[1] - 1)
                        for k in (0, x.shape[2] - 1)]).T
    shift = float(np.max(np.linalg.norm((a.affine @ corners - b.affine @ corners)[:3], axis=0)))
    numbers.update(max_voxel_size_diff=round(voxel, 4), max_affine_shift_mm=round(shift, 3))
    if voxel > 0.01:
        return False, "different voxel size", numbers
    if shift > affine_mm:
        return False, f"image position differs by {shift:.2f} mm (affine; limit {affine_mm:g} mm)", numbers
    both = (x > 0) & (y > 0)
    if both.sum() < 1000:
        return False, "too few overlapping voxels", numbers
    corr = float(np.corrcoef(x[both], y[both])[0, 1])
    numbers["corr"] = round(corr, 4)
    if not corr >= min_corr:
        return False, f"voxelwise correlation {corr:.3f} < {min_corr:g} (another image or a changed T1w)", numbers
    return True, "", numbers


def check(fs_dir: Path, t1w: list[Path], *, affine_mm: float = AFFINE_MM, min_corr: float = MIN_CORR,
          etiv: tuple[float, float] = ETIV_ML, scale: tuple[float, float] = TALAIRACH_SCALE) -> dict:
    """{"status": "usable" | "not_usable", "reason": ..., "numbers": {...}, "limits": {...}}."""
    limits = {"affine_mm": affine_mm, "min_corr": min_corr, "etiv_ml": list(etiv), "talairach_scale": list(scale)}
    record = {"fs_dir": str(fs_dir), "t1w": [str(path) for path in t1w], "limits": limits, "numbers": {}}

    def refuse(reason: str) -> dict:
        record.update(status="not_usable", reason=reason)
        return record
    fs_input = next((path for path in (fs_dir / "mri/rawavg.mgz", fs_dir / "mri/orig/001.mgz") if path.is_file()),
                    None)
    if fs_input is None:
        return refuse("no mri/rawavg.mgz or mri/orig/001.mgz (the FreeSurfer input is unknown)")
    if not t1w:
        return refuse("no T1w of this session to compare with")
    try:
        tried = [identity(fs_input, path, affine_mm, min_corr) for path in t1w]
        stats, xfm = fs_dir / "stats/aseg.stats", fs_dir / "mri/transforms/talairach.xfm"
        volume = etiv_ml(stats) if stats.is_file() else None
        factor = talairach_scale(xfm) if xfm.is_file() else None
    except Exception as exc:  # noqa: BLE001 - unreadable input: not usable
        return refuse(f"cannot read the images ({type(exc).__name__}: {str(exc)[:200]})")
    ok, reason, numbers = next((item for item in tried if item[0]),
                               max(tried, key=lambda item: item[2].get("corr", -1.0)))
    numbers.update(etiv_ml=None if volume is None else round(volume, 1),
                   talairach_scale=None if factor is None else round(factor, 3))
    record["numbers"] = numbers
    if not ok:
        return refuse(f"not this session's T1w: {reason}")
    if volume is None or not etiv[0] <= volume <= etiv[1]:
        return refuse(f"eTIV {'missing' if volume is None else '%.0f mL' % volume} outside {etiv[0]:g}-{etiv[1]:g} "
                      "mL (failed Talairach registration?)")
    if factor is None or not scale[0] <= factor <= scale[1]:
        return refuse(f"Talairach scale {'missing' if factor is None else '%.3f' % factor} outside "
                      f"{scale[0]:g}-{scale[1]:g}")
    record.update(status="usable", reason="")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--fs", type=Path, required=True, help="FreeSurfer subject folder")
    parser.add_argument("--t1", type=Path, nargs="+", required=True, help="this session's raw T1w image(s)")
    parser.add_argument("--out", type=Path, help="JSON record (default: standard output)")
    args = parser.parse_args()
    record = check(args.fs, args.t1)
    text = json.dumps(record, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

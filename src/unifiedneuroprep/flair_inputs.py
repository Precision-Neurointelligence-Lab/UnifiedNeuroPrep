"""FLAIR route input choice and resolution advisories.

Follows the source pipeline: when a visit has several T1w or FLAIR images, the one with the smallest voxel volume
(highest resolution) is used, then the larger field of view (more voxels), then the first name; 4D images and
images whose header cannot be read are never chosen. The choice is recorded instead of stopping the run.
2D FLAIR (slices thicker than 2 mm) and T1w voxels above 1.5 mm are processed with a review note: LST-AI was
trained on 3D FLAIR, and FreeSurfer surfaces and bullseye layers are less reliable at low T1w resolution.
"""
from __future__ import annotations

from pathlib import Path
import struct

from .preflight import nifti_header

FLAIR_2D_SLICE_MM = 2.0
T1W_LOW_RES_MM = 1.5


def candidates(folder: Path, suffix: str) -> list[Path]:
    return sorted({*folder.glob(f"*_{suffix}.nii"), *folder.glob(f"*_{suffix}.nii.gz")})


def choose(folder: Path, suffix: str) -> tuple[Path | None, str]:
    """Return the chosen image (or None) and the rule that chose it."""
    found = candidates(folder, suffix)
    if not found:
        return None, f"no {suffix} image"
    if len(found) == 1:
        return found[0], "single"
    ranked = []
    for path in found:
        try:
            header = nifti_header(path)
        except (OSError, EOFError, ValueError, struct.error):
            continue
        if header["volumes"] > 1:
            continue
        x, y, z = header["voxel_size"]
        nx, ny, nz = header["shape"]
        ranked.append((x * y * z, -(nx * ny * nz), path.name, path))
    if not ranked:
        return None, f"no readable 3D {suffix} among {len(found)} candidates"
    ranked.sort()
    best = ranked[0]
    return best[3], f"highest resolution of {len(found)} {suffix} candidates ({best[0]:.2f} mm3 voxels)"


def resolution_advisories(t1: Path | None, flair: Path | None) -> list[str]:
    notes = []
    for path, limit, message in ((flair, FLAIR_2D_SLICE_MM, "2D FLAIR (voxel {} mm): LST-AI was trained on 3D "
                                  "FLAIR, WMH are less reliable"),
                                 (t1, T1W_LOW_RES_MM, "low-resolution T1w (voxel {} mm): FreeSurfer surfaces and "
                                  "bullseye layers are less reliable")):
        if path is None:
            continue
        try:
            voxel = nifti_header(path)["voxel_size"]
        except (OSError, EOFError, ValueError, struct.error):
            continue
        if max(voxel) > limit:
            notes.append(f"{path.name}: " + message.format("x".join(f"{v:.2f}" for v in voxel)))
    return notes

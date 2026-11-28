"""Fast, dependency-free checks before costly BIDS preprocessing."""
from __future__ import annotations

import gzip
import json
import math
from pathlib import Path
import re
import struct


def nifti_header(path: Path) -> dict:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rb") as stream:
        head = stream.read(352)
    if len(head) < 348:
        raise ValueError("NIfTI header is truncated")
    if struct.unpack("<I", head[:4])[0] == 348:
        endian = "<"
    elif struct.unpack(">I", head[:4])[0] == 348:
        endian = ">"
    else:
        raise ValueError("not a NIfTI-1 image")
    dims = struct.unpack(endian + "8h", head[40:56])
    if dims[0] < 3 or any(value < 1 for value in dims[1:4]):
        raise ValueError("invalid NIfTI image dimensions")
    pixdim = struct.unpack(endian + "8f", head[76:108])
    qform, sform = struct.unpack(endian + "2h", head[252:256])
    return {"volumes": dims[4] if dims[0] >= 4 else 1,
            "shape": tuple(dims[1:4]), "voxel_size": tuple(round(abs(v), 3) for v in pixdim[1:4]),
            "tr": float(pixdim[4]) if dims[0] >= 4 else None,
            "orientation_known": qform > 0 or sform > 0}


def check_image(path: Path, *, min_volumes: int = 1) -> list[str]:
    issues = []
    try:
        header = nifti_header(path)
    except (OSError, EOFError, ValueError, struct.error) as exc:
        return [f"{path}: {exc}"]
    if not header["orientation_known"]:
        issues.append(f"{path}: qform and sform orientation are both missing")
    if header["volumes"] < min_volumes:
        issues.append(f"{path}: {header['volumes']} volume(s); at least {min_volumes} required")
    sidecar = path.with_name(path.name.removesuffix(".nii.gz").removesuffix(".nii") + ".json")
    if sidecar.is_file():
        try:
            data = json.loads(sidecar.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                issues.append(f"{sidecar}: expected a JSON object")
        except (OSError, ValueError) as exc:
            issues.append(f"{sidecar}: invalid JSON ({exc})")
    return issues


def inherited_metadata(path: Path, bids: Path) -> tuple[dict, list[str]]:
    """Validate and merge BIDS sidecars from dataset to the input run."""
    entities = dict(re.findall(r"(?:^|_)([A-Za-z]+)-([A-Za-z0-9]+)", path.name))
    folders = [bids, bids / path.relative_to(bids).parts[0]]
    if path.parent.parent.name.startswith("ses-"):
        folders.append(path.parent.parent)
    folders.append(path.parent)
    suffix = path.name.removesuffix(".nii.gz").removesuffix(".nii").rsplit("_", 1)[-1]
    merged: dict = {}
    issues = []
    for folder in folders:
        for sidecar in sorted(folder.glob(f"*{suffix}.json"), key=lambda p: (p.name.count("_"), p.name)):
            sidecar_entities = dict(re.findall(r"(?:^|_)([A-Za-z]+)-([A-Za-z0-9]+)", sidecar.name))
            if any(entities.get(key) != value for key, value in sidecar_entities.items()):
                continue
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("metadata must be a JSON object")
                merged.update(data)
            except (OSError, ValueError) as exc:
                issues.append(f"{sidecar}: invalid BIDS metadata ({exc})")
    return merged, issues


def check_dwi(path: Path, *, bids: Path | None = None, advisories: list[str] | None = None) -> list[str]:
    issues = check_image(path, min_volumes=7)
    stem = path.name.removesuffix(".nii.gz").removesuffix(".nii")
    bval = path.with_name(stem + ".bval")
    bvec = path.with_name(stem + ".bvec")
    for file in (bval, bvec):
        if not file.is_file():
            issues.append(f"missing gradient sidecar: {file}")
    if not bval.is_file() or not bvec.is_file():
        return issues
    try:
        values = [float(item) for item in bval.read_text(encoding="utf-8").split()]
        vectors = [[float(item) for item in line.split()] for line in
                   bvec.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not values or not all(math.isfinite(v) and v >= 0 for v in values):
            raise ValueError("b-values must be finite and nonnegative")
        if len(vectors) != 3 or any(len(row) != len(values) for row in vectors):
            raise ValueError("b-vectors must have three rows matching the b-values")
        if not all(math.isfinite(v) for row in vectors for v in row):
            raise ValueError("b-vectors contain non-finite values")
        if min(values) > 50:
            issues.append(f"{bval}: no b0 volume (b <= 50)")
        header = nifti_header(path)
        if len(values) != header["volumes"]:
            issues.append(f"{bval}: {len(values)} entries for {header['volumes']} image volumes")
        for index, value in enumerate(values):
            if value <= 50 or any(len(row) <= index for row in vectors):
                continue
            norm = math.sqrt(sum(row[index] ** 2 for row in vectors))
            if abs(norm - 1) > .05:
                if advisories is not None:
                    advisories.append(f"{bvec}: b-vector {index + 1} has norm {norm:.3f}; inspect gradient orientation")
                break
    except (OSError, EOFError, ValueError, struct.error) as exc:
        issues.append(f"{path}: invalid diffusion gradients ({exc})")
    if bids is not None:
        metadata, sidecar_issues = inherited_metadata(path, bids)
        issues.extend(sidecar_issues)
        if not metadata.get("PhaseEncodingDirection"):
            issues.append(f"{path}: PhaseEncodingDirection is missing from BIDS metadata")
        if not metadata.get("TotalReadoutTime") and not metadata.get("EffectiveEchoSpacing"):
            if advisories is not None:
                advisories.append(f"{path}: TotalReadoutTime and EffectiveEchoSpacing are both absent")
    return issues

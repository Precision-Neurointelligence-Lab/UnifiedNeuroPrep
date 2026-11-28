#!/usr/bin/env python3
"""Choose the T1w and FLAIR image of every visit of a BIDS tree for WMH segmentation, with review notes.
Standard library only.

usage: choose_flair_inputs.py <bids_dir> [--report choices.tsv]

Rule (recorded instead of stopping the run): when a visit has several candidates, take the smallest voxel volume
(highest resolution), then the larger field of view (more voxels), then the first name; 4D images and images whose
header cannot be read are never chosen. Notes for review (the visit is still processed):
  2d_flair       FLAIR slices thicker than 2 mm: LST-AI was trained on 3D FLAIR, WMH are less reliable
  low_res_t1w    T1w voxels above 1.5 mm: FreeSurfer surfaces and bullseye layers are less reliable
Visits with FLAIR but no usable T1w are listed with status SKIPPED (reason given); visits without FLAIR are not
FLAIR samples and get no row.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import struct
import sys
from pathlib import Path

FLAIR_2D_SLICE_MM = 2.0
T1W_LOW_RES_MM = 1.5


def nifti_header(path: Path) -> dict:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rb") as stream:
        raw = stream.read(540)
    for endian in "<>":
        if len(raw) >= 348 and struct.unpack(endian + "i", raw[:4])[0] == 348:
            dim = struct.unpack(endian + "8h", raw[40:56])
            pixdim = struct.unpack(endian + "8f", raw[76:108])
            break
        if len(raw) >= 540 and struct.unpack(endian + "i", raw[:4])[0] == 540:
            dim = struct.unpack(endian + "8q", raw[16:80])
            pixdim = struct.unpack(endian + "8d", raw[104:168])
            break
    else:
        raise ValueError("not a NIfTI header")
    volumes = int(dim[4]) if dim[0] >= 4 and dim[4] > 0 else 1
    return {"shape": [int(d) for d in dim[1:4]], "voxel": [abs(float(v)) for v in pixdim[1:4]], "volumes": volumes}


def choose(folder: Path, suffix: str) -> tuple[Path | None, str, list[float] | None]:
    found = sorted({*folder.glob(f"*_{suffix}.nii"), *folder.glob(f"*_{suffix}.nii.gz")})
    if not found:
        return None, f"no {suffix} image", None
    ranked = []
    for path in found:
        try:
            header = nifti_header(path)
        except (OSError, EOFError, ValueError, struct.error):
            continue
        if header["volumes"] > 1:
            continue
        x, y, z = header["voxel"]
        nx, ny, nz = header["shape"]
        ranked.append((x * y * z, -(nx * ny * nz), path.name, path, header["voxel"]))
    if not ranked:
        return None, f"no readable 3D {suffix} among {len(found)} candidates", None
    ranked.sort()
    best = ranked[0]
    rule = "single" if len(found) == 1 else \
        f"highest resolution of {len(found)} candidates ({best[0]:.2f} mm3 voxels)"
    return best[3], rule, best[4]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bids", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    bids = args.bids.resolve()
    rows = []
    for anat in sorted({*bids.glob("sub-*/anat"), *bids.glob("sub-*/ses-*/anat")}):
        visit = anat.parent
        label = visit.name if visit.name.startswith("sub-") else f"{visit.parent.name}_{visit.name}"
        flair, flair_rule, flair_vox = choose(anat, "FLAIR")
        if flair is None and flair_rule == "no FLAIR image":
            continue
        t1, t1_rule, t1_vox = choose(anat, "T1w")
        notes = []
        if flair_vox and max(flair_vox) > FLAIR_2D_SLICE_MM:
            notes.append("2d_flair (" + "x".join(f"{v:.2f}" for v in flair_vox) + " mm)")
        if t1_vox and max(t1_vox) > T1W_LOW_RES_MM:
            notes.append("low_res_t1w (" + "x".join(f"{v:.2f}" for v in t1_vox) + " mm)")
        status = "OK" if t1 and flair else "SKIPPED" if t1 is None and t1_rule == "no T1w image" else "FAIL"
        rows.append((label, status, str(t1 or ""), t1_rule, str(flair or ""), flair_rule, "; ".join(notes)))
    header = ("visit", "status", "t1w", "t1w_rule", "flair", "flair_rule", "review_notes")
    if args.report:
        with args.report.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(header)
            writer.writerows(rows)
    else:
        print("\t".join(header))
        for row in rows:
            print("\t".join(row))
    print(f"{len(rows)} visits with FLAIR; " + ", ".join(
        f"{s} {sum(r[1] == s for r in rows)}" for s in ("OK", "SKIPPED", "FAIL")), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

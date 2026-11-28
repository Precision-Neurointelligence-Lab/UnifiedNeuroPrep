#!/usr/bin/env python3
"""Shared NIfTI geometry check for the raw-BIDS pre-flights (check_raw_bids.py; usable for DWI and FLAIR images too). Standard library only (runs in any Python 3.6+, also inside the QSIRecon container); reads the
348-byte header only.

A wrong voxel size in the header changes the size of the head for every tool: in one released dataset a
T1w gave 2.0 mm for the left-right axis while its sidecar says SliceThickness 1, so the head was 322 mm
wide; fMRIPrep and FreeSurfer followed the header (brain mask over half of the brain, eTIV doubled, MNI warp wrong).
Findings (see references/lessons.md, pre-flight). Header and sidecar disagree when the largest voxel side is > 1.5x the largest of
SliceThickness / SpacingBetweenSlices of the sidecar; which one is wrong is decided by the extent the header gives
along that axis (matrix x voxel size; a head is < 250 mm):
  ERROR voxel_size_vs_sidecar  header extent > 250 mm: the header voxel size is wrong and every tool gets a stretched
                               head (203 x 2.0 = 406 mm, sidecar 1 mm). Check the head size on a picture;
                               a header-fixed copy (voxel data unchanged) in the view, or leave the image out
  WARN  sidecar_slice_mismatch header extent <= 250 mm: the header gives a head-sized image, so the sidecar slice value is
                               probably wrong or slices are missing (a 2D FLAIR: header 21 x 6.96 =
                               146 mm, sidecar 4 mm; a 2D T1w 28 x 5 mm with sidecar 1 mm); look at the image
  WARN  voxel_smaller_than_sidecar  the largest voxel side is < the smallest of SliceThickness / SpacingBetweenSlices
                               divided by 1.5: a squeezed head, or interpolated slices (GE ZIP) without
                               SpacingBetweenSlices in the sidecar; look at the image
  WARN  fov_too_large          the field of view (matrix x voxel size) is > 350 mm on one axis: larger than a head,
                               usually a wrong voxel size
Images without a sidecar slice value are checked for the field of view only.
"""
import gzip
import json
import struct
import sys
import zlib

RATIO = 1.5
HEAD_MAX_MM = 250.0
FOV_LIMIT_MM = 350.0


def header_geometry(path):
    """(matrix (3,), voxel size (3,)) from the NIfTI-1 header, or None when it cannot be read."""
    op = gzip.open if str(path).endswith(".gz") else open
    try:
        with op(str(path), "rb") as fh:
            h = fh.read(348)
    except (OSError, EOFError, zlib.error):
        return None
    if len(h) < 348:
        return None
    for end in ("<", ">"):
        if struct.unpack(end + "i", h[0:4])[0] == 348:
            dim = struct.unpack(end + "8h", h[40:56])
            pix = struct.unpack(end + "8f", h[76:108])
            return tuple(int(x) for x in dim[1:4]), tuple(abs(float(x)) for x in pix[1:4])
    return None


def own_sidecar(path):
    """The image's own JSON sidecar as a dict ({} when missing or not valid JSON)."""
    p = str(path)
    stem = p[:-7] if p.endswith(".nii.gz") else p[:-4] if p.endswith(".nii") else p
    try:
        with open(stem + ".json") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _num(v):
    try:
        v = float(v)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def geometry_findings(path, meta=None):
    """[(level, code, detail)]; meta = the merged sidecar (BIDS inheritance) or None for the image's own JSON."""
    g = header_geometry(path)
    if g is None:
        return []                      # unreadable headers are reported by the pre-flight itself
    dim, vox = g
    if min(dim) < 1 or min(vox) <= 0:
        return []
    meta = own_sidecar(path) if meta is None else meta
    ref = [x for x in (_num(meta.get("SliceThickness")), _num(meta.get("SpacingBetweenSlices"))) if x]
    out = []
    vmax = max(vox)
    vs = "x".join(f"{v:.2f}" for v in vox)
    refs = "/".join(f"{r:g}" for r in ref)
    if ref and vmax > RATIO * max(ref) + 0.01:
        ext = dim[vox.index(vmax)] * vmax
        if ext > HEAD_MAX_MM:
            out.append(("ERROR", "voxel_size_vs_sidecar",
                        f"voxel {vs} mm, sidecar SliceThickness / SpacingBetweenSlices {refs} mm, header extent {ext:.0f} mm "
                        "on that axis (> a head): header voxel size wrong"))
        else:
            out.append(("WARN", "sidecar_slice_mismatch",
                        f"voxel {vs} mm, sidecar SliceThickness / SpacingBetweenSlices {refs} mm, header extent {ext:.0f} mm "
                        "on that axis (head-sized): sidecar value wrong or slices missing; look at the image"))
    elif ref and vmax < min(ref) / RATIO - 0.01:
        out.append(("WARN", "voxel_smaller_than_sidecar",
                    f"voxel {vs} mm, sidecar SliceThickness / SpacingBetweenSlices {refs} mm: "
                    "squeezed head or interpolated slices; look at the image"))
    fov = [d * v for d, v in zip(dim, vox)]
    if max(fov) > FOV_LIMIT_MM:
        out.append(("WARN", "fov_too_large", f"field of view {'x'.join(f'{f:.0f}' for f in fov)} mm (matrix "
                    f"{'x'.join(str(d) for d in dim)}, voxel {vs} mm): larger than a head, wrong voxel size?"))
    return out


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, header_geometry(p), geometry_findings(p))

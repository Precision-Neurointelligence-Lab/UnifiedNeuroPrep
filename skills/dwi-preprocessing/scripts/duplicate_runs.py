#!/usr/bin/env python3
"""Find runs of one session that hold the same scan twice (used by check_dwi_inputs.py; standard library only).

Archives can list one acquisition twice: a second upload under a new image ID, one image converted twice, or a "split"
series that is a copy of the original. When sessions are built from the archive both copies become two runs of the same
session (run-01 / run-02), and the pipeline then delivers the scan twice: connectivity, tables and QC count it twice and
the two runs look perfectly reproducible.

duplicate_findings(images, meta) -> [(level, code, path, detail), ...] for the images of ONE session and one modality:
  ERROR duplicate_run      the voxel data equal those of an earlier run of the session (header dimensions, data type
                           and voxel size, then every voxel byte). The earlier run (sorted file name, i.e. the lower run
                           number) is the one to keep; leave this one out (move it out of the working BIDS view, record
                           it as an excluded run) and repoint field maps whose IntendedFor names it, then run again.
                           Stop the run on it: do not leave the session out, its kept run must be processed.
  WARN  same_acquisition   same SeriesNumber AND same AcquisitionTime in the sidecars as an earlier run, but the data
                           differ (e.g. a split or partial conversion of different length): look at both before deciding.
                           Echoes and parts (magnitude / phase) of one run share these values and are not compared.
Cost: the header + the first 4 MB of voxel data of every image that shares its dimensions with another image of the
session; the whole image only when those first bytes are equal (i.e. almost only for real duplicates).

usage: duplicate_runs.py <image> <image> [...]   (images of one session; prints the ERROR rows)
"""
import gzip
import hashlib
import re
import struct
import zlib
from pathlib import Path

PREFIX = 4 << 20
RUN_PART = re.compile(r"_(?:echo|part)-[A-Za-z0-9]+")


def _open(p):
    return gzip.open(p, "rb") if str(p).endswith(".gz") else open(p, "rb")


def header_key(p):
    """(dim[0:8], datatype, pixdim[1:5], vox_offset) or None when the header cannot be read."""
    try:
        with _open(p) as fh:
            h = fh.read(352)
    except (OSError, EOFError, zlib.error):
        return None
    if len(h) < 348:
        return None
    e = "<" if struct.unpack("<I", h[:4])[0] == 348 else ">"
    dim = struct.unpack(e + "8h", h[40:56])
    datatype = struct.unpack(e + "h", h[70:72])[0]
    pix = tuple(round(x, 4) for x in struct.unpack(e + "8f", h[76:108])[1:5])
    try:
        vox = int(struct.unpack(e + "f", h[108:112])[0]) or 352
    except (ValueError, OverflowError):      # NaN or infinite vox_offset
        vox = 352
    return dim, datatype, pix, vox


def voxel_digest(p, vox_offset, limit=None):
    """SHA-1 of the voxel bytes (from vox_offset; the first `limit` bytes, or all), None on a read error."""
    h = hashlib.sha1()
    try:
        with _open(p) as fh:
            fh.read(vox_offset)
            left = limit
            while left is None or left > 0:
                chunk = fh.read(1 << 22 if left is None else min(1 << 22, left))
                if not chunk:
                    break
                h.update(chunk)
                if left is not None:
                    left -= len(chunk)
    except (OSError, EOFError, zlib.error):
        return None
    return h.hexdigest()


def duplicate_findings(images, meta=None):
    """images: Paths of one session and modality; meta: function Path -> merged sidecar dict (optional)."""
    images = sorted(Path(p) for p in images)
    out, dup_of = [], {}
    keys = {p: header_key(p) for p in images}
    groups = {}
    for p in images:
        if keys[p] is not None:
            groups.setdefault(keys[p][:3], []).append(p)
    for grp in groups.values():
        if len(grp) < 2:
            continue
        pre = {p: voxel_digest(p, keys[p][3], PREFIX) for p in grp}
        full = {}
        for i, p in enumerate(grp):
            for q in grp[:i]:
                if q in dup_of or pre[p] is None or pre[p] != pre[q]:
                    continue
                for x in (p, q):
                    if x not in full:
                        full[x] = voxel_digest(x, keys[x][3])
                if full[p] is not None and full[p] == full[q]:
                    dup_of[p] = q
                    break
    for p, q in sorted(dup_of.items()):
        out.append(("ERROR", "duplicate_run", p, f"same voxel data as {q.name}: keep {q.name}, leave this run out "
                    f"(move it out of the working BIDS view, record it as an excluded run, repoint field maps that "
                    f"name it), then run again"))
    if meta is not None:
        seen = {}
        for p in images:
            m = meta(p) or {}
            sn, at = m.get("SeriesNumber"), m.get("AcquisitionTime")
            if sn is None or at in (None, "", "None"):
                continue
            k = (str(sn), str(at))
            if k in seen and p not in dup_of and RUN_PART.sub("", seen[k].name) != RUN_PART.sub("", p.name):
                out.append(("WARN", "same_acquisition", p, f"SeriesNumber {sn} and AcquisitionTime {at} as "
                            f"{seen[k].name}, but different data: a split or partial copy? look at both"))
            seen.setdefault(k, p)
    return out


if __name__ == "__main__":
    import sys
    for r in duplicate_findings(sys.argv[1:]):
        print(*r, sep="\t")

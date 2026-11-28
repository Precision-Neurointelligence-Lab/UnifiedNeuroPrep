#!/usr/bin/env python3
"""Write the missing intensity intercept into NIfTI-1 headers (pre-flight ERROR negative_intensity). Standard library.

Case (one vendor's T1w converted by dcm2niix): scl_slope is set, scl_inter is 0, and the integers are stored centred
on 0 (e.g. int16 -32268..32267), so most of the head and the background are negative after scaling and recon-all
fails Talairach (`mpr2mni305 failed`) or runs on a shifted image. Other images of the same scanner carried
scl_inter = -raw_min x slope (raw minimum -> 0). This tool writes exactly that: scl_inter = -raw_min x slope
(slope 0 / NaN = 1). Only bytes 112-119 (scl_slope, scl_inter) change; the voxel bytes are compared after the write.

Use it on a WORKING COPY / hard-linked view: the file is replaced by rename, so the original raw file under another
name or link keeps the old header. Never on raw data in place. Compare with other images of the same scanner and
protocol first: the fix assumes the background should be 0, it does not invent contrast. Sessions that already ran
on the shifted image must be rerun from scratch, even if they "succeeded".

  python3 fix_nifti_intercept.py <file.nii[.gz]> ... [--from-preflight <pre-flight report>] [--apply] [--manifest out.tsv]
--from-preflight takes every existing .nii / .nii.gz path named on a negative_intensity line of a check_raw_bids.py
report. Without --apply: shows what it would write. Files that are not mostly negative (first 4 slices) are skipped.
"""
import argparse
import gzip
import os
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nifti_intensity import negative_fraction  # noqa: E402

INT_TYPES = {2: ("B", 0), 4: ("h", -32768), 8: ("i", -2 ** 31), 256: ("b", -128), 512: ("H", 0), 768: ("I", 0)}


def read(path):
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rb") as fh:
        return bytearray(fh.read())


def write(path, buf):
    """Write a hidden copy next to the file (same file system, same extension); the caller renames it over the file."""
    ext = ".nii.gz" if str(path).endswith(".gz") else ".nii"
    fd, tmp = tempfile.mkstemp(prefix=".fixint_", suffix=ext, dir=str(Path(path).parent))
    os.close(fd)
    if str(path).endswith(".gz"):
        with gzip.open(tmp, "wb", compresslevel=6) as g:
            g.write(bytes(buf))
    else:
        Path(tmp).write_bytes(bytes(buf))
    return tmp


def plan(path):
    """(slope, raw_min, new_inter) or a reason string."""
    nf = negative_fraction(path)
    if nf is None:
        return "header not readable / not a plain number type"
    if nf <= 0.5:
        return f"not mostly negative ({nf:.0%})"
    buf = read(path)
    if struct.unpack("<i", buf[0:4])[0] != 348:
        return "not a little-endian NIfTI-1 file"
    code = struct.unpack("<h", buf[70:72])[0]
    if code not in INT_TYPES:
        return f"datatype {code} is not an integer type: not a missing-intercept case"
    slope, inter = struct.unpack("<2f", buf[112:120])
    if inter == inter and inter != 0:
        return f"scl_inter is already {inter}: not a missing-intercept case"
    import array
    off = int(struct.unpack("<f", buf[108:112])[0])
    a = array.array(INT_TYPES[code][0])
    data = bytes(buf[off:])
    a.frombytes(data[: len(data) // a.itemsize * a.itemsize])
    if sys.byteorder != "little":
        a.byteswap()
    slope = 1.0 if (not slope or slope != slope) else slope
    rmin = min(a)
    return slope, rmin, -rmin * slope


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--from-preflight", type=Path, help="take every path with code negative_intensity from this report")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--manifest", type=Path, help="TSV of the changes (appended)")
    a = ap.parse_args()
    files = list(a.files)
    if a.from_preflight:
        for line in open(a.from_preflight):
            p = line.rstrip("\n").split("\t")
            if "negative_intensity" in p:
                files += [Path(x) for x in p if ".nii" in x and Path(x).is_file()]
    rows, n_fix = [], 0
    for f in files:
        r = plan(f)
        if isinstance(r, str):
            print(f"skip {f}: {r}")
            continue
        slope, rmin, inter = r
        print(f"{'fix' if a.apply else 'would fix'} {f}: scl_slope {slope}, raw min {rmin} -> scl_inter {inter}")
        rows.append(f"{f}\t{slope}\t{rmin}\t{inter}")
        if not a.apply:
            continue
        buf = read(f)
        off = int(struct.unpack("<f", buf[108:112])[0])
        old = bytes(buf[off:])
        buf[112:120] = struct.pack("<2f", slope, inter)
        tmp = write(f, buf)
        new = read(tmp)
        ok = bytes(new[off:]) == old and abs(struct.unpack("<f", new[116:120])[0] - inter) <= 1e-3 * max(1.0, abs(inter))
        if not ok:
            os.unlink(tmp)
            raise SystemExit(f"check failed, nothing changed: {f}")
        os.replace(tmp, f)
        n_fix += 1
    if a.apply and a.manifest and rows:
        new_file = not a.manifest.exists()
        with open(a.manifest, "a") as m:
            if new_file:
                m.write("file\tscl_slope\traw_min\tscl_inter_written\n")
            m.write("\n".join(rows) + "\n")
    print(f"{len(rows)} file(s) {'fixed' if a.apply else 'to fix (dry run, --apply writes)'}")
    return 0 if (n_fix == len(rows) or not a.apply) else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""NIfTI intensity check shared by check_raw_bids.py and fix_nifti_intercept.py. Standard library only (Python 3.6+).

negative_fraction(path) -> fraction of clearly negative voxels in the first 4 slices of the first volume, after
scl_slope / scl_inter. The edge of the field of view is mostly background and must be >= 0 in a magnitude image; a
missing intercept (scl_slope set, scl_inter 0, integers stored centred on 0) puts most of it near -max (seen with one
vendor's T1w after dcm2niix: ~97 %, recon-all failed Talairach). "Clearly negative" = below -1 % of the largest
magnitude in the sample: rounding of slope x raw + inter leaves -1e-5 backgrounds in normal images.
The pre-flight reports ERROR negative_intensity when the fraction is > NEGATIVE_LIMIT.

  python3 nifti_intensity.py <file.nii[.gz]> ...
"""
import array
import gzip
import struct
import sys
import zlib

NIFTI_TYPES = {2: "B", 4: "h", 8: "i", 16: "f", 64: "d", 256: "b", 512: "H", 768: "I"}  # datatype -> array code
NEGATIVE_LIMIT = 0.5


def negative_fraction(path, n_slices=4):
    """None when the header cannot be read or the data type is not a plain number type."""
    op = gzip.open if str(path).endswith(".gz") else open
    try:
        with op(str(path), "rb") as fh:
            h = fh.read(352)
            if len(h) < 348 or struct.unpack("<i", h[0:4])[0] != 348:
                return None
            dim = struct.unpack("<8h", h[40:56])
            code = NIFTI_TYPES.get(struct.unpack("<h", h[70:72])[0])
            off = int(struct.unpack("<f", h[108:112])[0])
            slope, inter = struct.unpack("<2f", h[112:120])
            if code is None or dim[1] < 1 or dim[2] < 1:
                return None
            n = dim[1] * dim[2] * max(1, min(n_slices, dim[3]))
            fh.read(max(0, off - 352))
            vals = array.array(code)
            raw = fh.read(n * vals.itemsize)
    except (OSError, EOFError, zlib.error, struct.error):
        return None
    raw = raw[: len(raw) // vals.itemsize * vals.itemsize]
    if not raw:
        return None
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    if not slope or slope != slope:  # 0 or NaN = no scaling (NIfTI rule)
        slope, inter = 1.0, 0.0
    inter = 0.0 if inter != inter else inter
    sample = [v * slope + inter for v in vals[::7]]  # every 7th voxel is plenty and keeps the pre-flights fast
    tol = 0.01 * max(abs(v) for v in sample)
    return sum(1 for v in sample if v < -tol) / len(sample)


def negative_finding(path):
    """(code, detail) when the image fails the check, else None."""
    nf = negative_fraction(path)
    if nf is not None and nf > NEGATIVE_LIMIT:
        return "negative_intensity", (f"{nf:.0%} of the first slices < 0 (missing intercept? "
                                      "fix_nifti_intercept.py)")
    return None


if __name__ == "__main__":
    for p in sys.argv[1:]:
        print(p, negative_fraction(p), negative_finding(p))

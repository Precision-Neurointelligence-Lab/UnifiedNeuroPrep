#!/usr/bin/env python3
"""Set NaN voxels of DSI Studio fib maps to 0 in a local copy, before step 04 (added 2026-11-03).

usage: fix_fib_nan.py <in.fib.gz> <out.fib.gz> [--vars gfa] [--report fixed.tsv]

Why: QSIRecon's GQI fib can hold a few NaN voxels in the gfa map (for example, a few brain voxels where
GFA is 0/0). DSI Studio averages the map along every streamline for --connectivity_value=gfa, so one NaN voxel turns
the mean GFA of every region pair whose streamlines pass it into NaN (observed in many scans, including pairs with thousands of
streamlines). Tracking itself uses QA, so the streamlines are not affected; only the gfa connectivity values are.
A NaN GFA voxel carries no anisotropy information; 0 adds one zero sample to means over many samples.

The fib is MATLAB v4: a sequence of (20-byte header, name, data) records. Only the data of the named float variables
is changed; every other byte is copied unchanged. The report lists variable and number of voxels set to 0.
"""
import argparse
import gzip
import os
import struct
import sys

import numpy as np

SIZE = {0: 8, 1: 4, 2: 4, 3: 2, 4: 2, 5: 1}          # MAT v4 precision code P -> bytes
FLOAT = {0: "<f8", 1: "<f4"}
CHUNK = 64 << 20


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--vars", default="gfa", help="comma-separated float variables to fix (default gfa)")
    ap.add_argument("--report")
    a = ap.parse_args()
    want = set(a.vars.split(","))
    fixed = {}
    tmp = a.dst + ".part"
    with gzip.open(a.src, "rb") as fi, gzip.open(tmp, "wb", compresslevel=1) as fo:
        while True:
            h = fi.read(20)
            if not h:
                break
            if len(h) < 20:
                sys.exit(f"{a.src}: truncated header")
            t, m, n, imag, nl = struct.unpack("<5i", h)
            name_b = fi.read(nl)
            name = name_b.rstrip(b"\0").decode("latin-1")
            p = (t % 100) // 10
            nbytes = m * n * SIZE[p] * (2 if imag else 1)
            fo.write(h)
            fo.write(name_b)
            if name in want and p in FLOAT and not imag:
                x = np.frombuffer(fi.read(nbytes), dtype=FLOAT[p]).copy()
                bad = ~np.isfinite(x)
                fixed[name] = int(bad.sum())
                x[bad] = 0
                fo.write(x.tobytes())
            else:
                left = nbytes
                while left:
                    b = fi.read(min(CHUNK, left))
                    if not b:
                        sys.exit(f"{a.src}: truncated data in {name}")
                    fo.write(b)
                    left -= len(b)
    os.replace(tmp, a.dst)
    for v in want - set(fixed):
        fixed[v] = -1                                   # variable not in this fib
    if a.report:
        with open(a.report, "w") as fh:
            fh.write("variable\tvoxels_set_to_0\n")
            fh.writelines(f"{k}\t{v}\n" for k, v in sorted(fixed.items()))
    print("fib NaN fix: " + ", ".join(f"{k} {v} voxel(s)" for k, v in sorted(fixed.items())))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Pilot sessions of a WMH dataset: n config rows that cover the kinds of input first, then typical ones.

  select_pilot.py <sessions.tsv> <n> [<rows to choose from, comma list>]

Kind of a row = (FLAIR shape + voxel size, T1w shape + voxel size, existing FreeSurfer or recon-all). One row of each
kind, the most common kinds first; if n is larger than the number of kinds, rows spread evenly over the config fill
the rest. Prints the chosen rows as one comma list. Reads NIfTI headers only (nibabel).
"""
import csv
import sys
from collections import OrderedDict


def sig(p):
    try:
        import nibabel as nib
        h = nib.load(p).header
        return "x".join(str(int(s)) for s in h.get_data_shape()[:3]) + "@" + "x".join(f"{z:.1f}" for z in h.get_zooms()[:3])
    except Exception:
        return "unreadable"


def main():
    conf, n = sys.argv[1], int(sys.argv[2])
    allowed = set(int(x) for x in (sys.argv[3] if len(sys.argv) > 3 else "").split(",") if x.strip())
    rows = [(i, r) for i, r in enumerate(csv.DictReader(open(conf), delimiter="\t"), 1) if not allowed or i in allowed]
    kinds = OrderedDict()
    for i, r in rows:
        k = (sig(r["flair"]), sig(r["t1"]), r.get("fs_dir", "-") not in ("", "-"))
        kinds.setdefault(k, []).append(i)
    chosen = []
    for k, ids in sorted(kinds.items(), key=lambda kv: -len(kv[1])):
        if len(chosen) < n:
            chosen.append(ids[len(ids) // 2])
    rest = [i for i, _ in rows if i not in chosen]
    while len(chosen) < n and rest:
        step = max(1, len(rest) // (n - len(chosen) + 1))
        pick = rest[min(len(rest) - 1, step - 1)]
        chosen.append(pick)
        rest.remove(pick)
    print(",".join(str(x) for x in sorted(chosen)))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Validation: compare this pipeline's session outputs with the original pipeline's outputs of the same inputs.

  compare_with_original.py --ours <DATA_ROOT>/sessions --original <folder with sub-X/{lst_ai,regional_stats,...}>
                           --out <report.md> [--sessions sub-X_ses-Y,...]

Per session (ours sub-X_ses-Y <-> original sub-X):
  lst_ai       binary mask: voxels, Dice, voxels only in one; probability map: max / mean absolute difference
  tables       every numeric cell of every regional_stats CSV both have (wmh_summary, bullseye, jhu, mni_lobar,
               mni_lobar_bianca_masked; wmparc txt): number of cells, identical, max absolute and relative difference,
               and the largest differences by name
  transforms   flair2t1.mat, t1_to_mni_affine.mat: max absolute element difference
Expected: identical (or round-off) when the same FreeSurfer is reused and LST-AI is deterministic; small differences
when LST-AI's registration ran multi-threaded in one of the runs, or when FreeSurfer differs (version / run).
Needs numpy, nibabel (the lab's shared venv).
"""
import argparse
import csv
import math
from pathlib import Path

import nibabel as nib
import numpy as np


def num(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def cells(path):
    """{(row key, column): value} of a CSV (first column = row key) or a FreeSurfer stats txt (StructName rows)."""
    out = {}
    if path.suffix == ".csv":
        rows = list(csv.reader(open(path)))
        if not rows:
            return out
        head = rows[0]
        # identity columns differ by construction (sub-X_ses-Y here, sub-X in the original): never part of the key
        ident = {"site", "subject", "session", "subject_id", "session_id", "time_id", "bids_session"}
        keycols = [i for i, h in enumerate(head) if h not in ident
                   and num(rows[1][i] if len(rows) > 1 and i < len(rows[1]) else "") is None]
        skip = {i for i, h in enumerate(head) if h in ident}
        for r in rows[1:]:
            key = "|".join(r[i] for i in keycols if i < len(r))
            for i, h in enumerate(head):
                if i < len(r) and i not in keycols and i not in skip and num(r[i]) is not None:
                    out[(key, h)] = num(r[i])
    else:
        cols = None
        for line in open(path, errors="replace"):
            if line.startswith("# ColHeaders"):
                cols = line.split()[2:]
            elif not line.startswith("#") and cols and line.strip():
                f = line.split()
                d = dict(zip(cols, f))
                for c, v in d.items():
                    if c not in ("StructName", "Index", "SegId") and num(v) is not None:
                        out[(d.get("StructName", d.get("SegId", "")), c)] = num(v)
    return out


def compare_tables(a, b):
    ca, cb = cells(a), cells(b)
    keys = sorted(set(ca) & set(cb))
    if not keys:
        return f"no common cells ({len(ca)} vs {len(cb)})", []
    diffs = []
    for k in keys:
        d = abs(ca[k] - cb[k])
        rel = d / max(abs(ca[k]), abs(cb[k]), 1e-9)
        diffs.append((d, rel, k, ca[k], cb[k]))
    same = sum(1 for d in diffs if d[0] <= 1e-6 * max(1, abs(d[3])))
    diffs.sort(reverse=True)
    txt = (f"{len(keys)} cells, {same} identical, max abs diff {diffs[0][0]:.4g}, max rel diff "
           f"{max(d[1] for d in diffs):.3%}" + (f"; only ours {len(set(ca) - set(cb))}, only original "
                                               f"{len(set(cb) - set(ca))}" if set(ca) ^ set(cb) else ""))
    return txt, [d for d in diffs[:3] if d[0] > 0]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ours", required=True, type=Path)
    ap.add_argument("--original", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--sessions", default="")
    a = ap.parse_args()
    tags = [t for t in a.sessions.split(",") if t] or sorted(p.name for p in a.ours.glob("sub-*_ses-*") if p.is_dir())
    lines = [f"# Validation: {a.ours} vs {a.original}", ""]
    for t in tags:
        ours, orig = a.ours / t, a.original / t.split("_ses-")[0]
        lines += [f"## {t}", ""]
        if not (ours / "regional_stats").is_dir() or not orig.is_dir():
            lines += ["not comparable (missing outputs)", ""]
            continue
        mo, mr = ours / "lst_ai" / "wmh_mask.nii.gz", orig / "lst_ai" / "wmh_mask.nii.gz"
        if mo.exists() and mr.exists():
            x, y = np.asanyarray(nib.load(mo).dataobj) > 0, np.asanyarray(nib.load(mr).dataobj) > 0
            inter = int((x & y).sum())
            dice = 2 * inter / max(int(x.sum() + y.sum()), 1)
            lines.append(f"- LST-AI mask: ours {int(x.sum())} voxels, original {int(y.sum())}, Dice {dice:.4f}, "
                         f"only ours {int((x & ~y).sum())}, only original {int((~x & y).sum())}")
            po, pr = ours / "lst_ai" / "wmh_prob.nii.gz", orig / "lst_ai" / "wmh_prob.nii.gz"
            if po.exists() and pr.exists():
                p, q = np.asanyarray(nib.load(po).dataobj, dtype=float), np.asanyarray(nib.load(pr).dataobj, dtype=float)
                lines.append(f"- LST-AI probability: max abs diff {np.abs(p - q).max():.4g}, mean {np.abs(p - q).mean():.3g}")
        for m in ("flair2t1.mat", "t1_to_mni_affine.mat"):
            fo, fr = ours / "registrations" / m, orig / "registrations" / m
            if fo.exists() and fr.exists():
                lines.append(f"- {m}: max abs element diff {np.abs(np.loadtxt(fo) - np.loadtxt(fr)).max():.4g}")
        for f in sorted((ours / "regional_stats").glob("*")):
            g = orig / "regional_stats" / f.name
            if f.suffix not in (".csv", ".txt") or not g.exists():
                continue
            txt, top = compare_tables(f, g)
            lines.append(f"- {f.name}: {txt}")
            for d, rel, k, vo, vr in top:
                lines.append(f"    - {k[0]} / {k[1]}: ours {vo:.6g}, original {vr:.6g} ({rel:.2%})")
        lines.append("")
    a.out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()

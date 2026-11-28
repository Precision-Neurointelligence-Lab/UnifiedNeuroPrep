#!/usr/bin/env python3
"""Aggregate per-session FreeSurfer stats into one CSV with exactly the lab's 277-column layout
(<DS>_freesurfer_stats_all.csv on Box: sub, ses, aseg_* from aseg.stats, lh/rh area|gmvol|thick per DK region
and lh/rh cortex NumVert/WhiteSurfArea/MeanThickness from ?h.aparc.stats).

usage: aggregate_fs_stats.py <freesurfer_min_dir> <out.csv> [--columns lab_fs_stats_columns.txt]

<freesurfer_min_dir> holds sub-X_ses-Y/stats/{aseg,lh.aparc,rh.aparc}.stats (as written by
fmriprep_session_array.sbatch) or any FreeSurfer SUBJECTS_DIR whose subject dirs are named sub-X_ses-Y.
"""
import argparse
import csv
import re
import sys
from pathlib import Path


def parse_stats(path):
    measures, rows, cols = {}, [], None
    for line in path.read_text().splitlines():
        if line.startswith('# Measure'):
            parts = [p.strip() for p in line[len('# Measure'):].split(',')]
            measures[parts[1]] = float(parts[3])  # key = short name (BrainSegVol, eTIV, NumVert, ...)
        elif line.startswith('# ColHeaders'):
            cols = line.split()[2:]
        elif line and not line.startswith('#') and cols:
            rows.append(dict(zip(cols, line.split())))
    return measures, rows


def session_features(stats_dir):
    f = {}
    m, rows = parse_stats(stats_dir / 'aseg.stats')
    for k, v in m.items():
        f[f'aseg_{k}'] = v
    for r in rows:
        f[f"aseg_vol_{r['StructName']}"] = float(r['Volume_mm3'])
    for h in ('lh', 'rh'):
        m, rows = parse_stats(stats_dir / f'{h}.aparc.stats')
        for k in ('NumVert', 'WhiteSurfArea', 'MeanThickness'):
            f[f'{h}_cortex_{k}'] = m.get(k)
        for r in rows:
            n = r['StructName']
            f[f'{h}_area_{n}'] = float(r['SurfArea'])
            f[f'{h}_gmvol_{n}'] = float(r['GrayVol'])
            f[f'{h}_thick_{n}'] = float(r['ThickAvg'])
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('fs_dir')
    ap.add_argument('out_csv')
    ap.add_argument('--columns', default=str(Path(__file__).with_name('lab_fs_stats_columns.txt')))
    a = ap.parse_args()
    columns = [c for c in Path(a.columns).read_text().split() if c]
    out, missing = [], []
    for d in sorted(Path(a.fs_dir).glob('sub-*_ses-*')):
        mm = re.fullmatch(r'sub-(.+)_ses-(.+)', d.name)
        sd = d / 'stats'
        if not (sd / 'aseg.stats').exists():
            missing.append(d.name)
            continue
        row = {'sub': mm.group(1), 'ses': mm.group(2)}
        row.update(session_features(sd))
        out.append(row)
    extra = sorted({k for r in out for k in r} - set(columns))
    with open(a.out_csv, 'w', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction='ignore')
        w.writeheader()
        w.writerows(out)
    print(f'{len(out)} sessions -> {a.out_csv}; {len(columns)} columns; skipped (no aseg.stats): {len(missing)}')
    if extra:
        print('features present but not in the lab column set (dropped):', extra, file=sys.stderr)


if __name__ == '__main__':
    main()

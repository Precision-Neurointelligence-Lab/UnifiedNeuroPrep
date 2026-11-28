#!/usr/bin/env python3
"""
Dataset overview printed BEFORE any organization step (step 0 of the mri-data-organization skill).

Counts subjects, imaging time points (sessions) and runs per modality from the labels the source already carries
(file names, .mat label cells, table columns), then the long/cross split (>= MIN_TP time points = long) per modality
and for the union, and how many time points / subjects have both modalities. Reads names and label arrays only
(no images), so it runs in seconds.

These are LABEL-BASED counts: identity / time-point verification, failed sessions and runs that cannot be organized
are applied later; the final report then gives the final numbers. Show both and explain the difference.

Sources (repeat --source; MODALITY is any name, e.g. T1, fMRI, DWI):
  MODALITY=glob:<pattern>                 file names matching the glob (e.g. .../sub-*/ses-*/anat/*_T1w.nii.gz)
  MODALITY=mat:<file.mat>:<variable>      cell/char array of labels (v5 via scipy, v7.3 via h5py)
  MODALITY=table:<file.csv|tsv>[:<col>]   labels in one column (default: first); header-less TSV -> column index
  MODALITY=pairs:<file.csv|tsv>:<subcol>,<sescol>   subject and session in two columns (names or 0-based indices)
  MODALITY=list:<file.txt>                one label per line
Labels are parsed with --pattern (named groups sub, ses, optional run). Default = BIDS `sub-X_ses-Y[..._run-N]`.
A dataset with its own label scheme, e.g. <ID>_d<days>: --pattern '(?P<sub>[A-Z0-9]+)_(?P<ses>d\\d{4})'

Example:
  python3 dataset_overview.py --name MyStudy \\
    --source "T1=glob:<bids>/sub-*/ses-*/anat/*_T1w.nii.gz" \\
    --source "fMRI=glob:<bids>/sub-*/ses-*/func/*_task-rest*_bold.nii.gz" \\
    --source "fMRI_delivered=mat:<delivered>/ROI_FC.mat:subject_id" \\
    --out <work dir>/overview.md
Requires pandas (scipy / h5py only for mat sources).
"""
import argparse
import collections
import glob
import os
import re
import sys

import pandas as pd

DEFAULT_PATTERN = r"sub-(?P<sub>[A-Za-z0-9]+)_ses-(?P<ses>[A-Za-z0-9]+)(?:_.*?run-(?P<run>[A-Za-z0-9]+))?"


def read_mat_labels(path, var):
    try:
        import scipy.io as sio
        m = sio.loadmat(path, variable_names=[var], squeeze_me=True)
        arr = m[var]
        return [str(x) for x in (arr.ravel() if hasattr(arr, "ravel") else [arr])]
    except NotImplementedError:  # MATLAB v7.3 = HDF5
        import h5py
        out = []
        with h5py.File(path, "r") as h:
            d = h[var]
            for ref in d[()].ravel():
                out.append("".join(chr(c) for c in h[ref][()].ravel()))
        return out


def read_table(path):
    sep = "\t" if path.endswith((".tsv", ".txt")) else ","
    df = pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False)
    return df


def col(df, c, path):
    if c in df.columns:
        return df[c]
    if c.isdigit():  # header-less file: re-read without header
        sep = "\t" if path.endswith((".tsv", ".txt")) else ","
        return pd.read_csv(path, sep=sep, dtype=str, header=None, keep_default_na=False)[int(c)]
    raise SystemExit(f"column {c} not in {path}: {list(df.columns)[:20]}")


def load_source(spec, rx):
    """-> DataFrame(sub, ses, run, label, source)"""
    mod, rest = spec.split("=", 1)
    kind, arg = rest.split(":", 1)
    rows, unparsed = [], []
    if kind == "pairs":
        path, cols = arg.rsplit(":", 1)
        sc, ec = cols.split(",")
        df = read_table(path)
        for s, e in zip(col(df, sc, path), col(df, ec, path)):
            rows.append(dict(sub=s.replace("sub-", ""), ses=e.replace("ses-", ""), run=None, label=f"{s}/{e}"))
        src = path
    else:
        if kind == "glob":
            labels = [os.path.basename(p) for p in sorted(glob.glob(arg))]
            src = arg
        elif kind == "mat":
            path, var = arg.rsplit(":", 1)
            labels, src = read_mat_labels(path, var), path
        elif kind == "table":
            path, c = arg.rsplit(":", 1) if re.search(r":[^/]+$", arg) else (arg, None)
            df = read_table(path)
            labels = list(col(df, c, path) if c else df.iloc[:, 0])
            src = path
        elif kind == "list":
            labels, src = [x.strip() for x in open(arg) if x.strip()], arg
        else:
            raise SystemExit(f"unknown source kind {kind}")
        for item in labels:
            m = rx.search(item)
            if not m:
                unparsed.append(item)
                continue
            g = m.groupdict()
            rows.append(dict(sub=g["sub"], ses=g["ses"], run=g.get("run"), label=item))
    df = pd.DataFrame(rows, columns=["sub", "ses", "run", "label"])
    df["modality"] = mod
    df["source"] = src
    return mod, df, unparsed


def split_counts(sessions, min_tp):
    """sessions: DataFrame(sub, ses) unique -> dict of counts"""
    n_tp = sessions.groupby("sub").size()
    long_s = n_tp[n_tp >= min_tp]
    return dict(subjects=len(n_tp), time_points=int(n_tp.sum()),
                long_subjects=len(long_s), long_time_points=int(long_s.sum()),
                cross_subjects=int((n_tp < min_tp).sum()), cross_time_points=int(n_tp[n_tp < min_tp].sum()),
                tp_per_subject={int(k): v for k, v in sorted(collections.Counter(n_tp.values).items())})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True)
    ap.add_argument("--source", action="append", required=True)
    ap.add_argument("--pattern", default=DEFAULT_PATTERN)
    ap.add_argument("--min-tp", type=int, default=2, help="time points needed for 'long' (default 2)")
    ap.add_argument("--out", help="also write the overview as markdown")
    a = ap.parse_args()
    rx = re.compile(a.pattern)

    parts, warn = [], []
    for spec in a.source:
        mod, df, unparsed = load_source(spec, rx)
        parts.append(df)
        if unparsed:
            warn.append(f"{mod} {df.source.iloc[0] if len(df) else spec}: {len(unparsed)} labels not parsed, e.g. {unparsed[:3]}")
    allr = pd.concat(parts, ignore_index=True)
    mods = list(dict.fromkeys(allr.modality))

    lines = [f"# Overview — {a.name} (label-based, before identity verification)", ""]
    lines += ["| modality | labels (files/runs) | duplicate labels | sessions | subjects | long subj / TP | cross subj | runs per session |",
              "|---|---|---|---|---|---|---|---|"]
    per_mod = {}
    for m in mods:
        d = allr[allr.modality == m]
        ses = d[["sub", "ses"]].drop_duplicates()
        c = split_counts(ses, a.min_tp)
        per_mod[m] = (ses, c)
        rps = {int(k): v for k, v in sorted(collections.Counter(d.groupby(["sub", "ses"]).size().values).items())}
        lines.append(f"| {m} | {len(d)} | {int(d.label.duplicated().sum())} | {c['time_points']} | {c['subjects']} | "
                     f"{c['long_subjects']} / {c['long_time_points']} | {c['cross_subjects']} | {rps} |")
    union = allr[["sub", "ses"]].drop_duplicates()
    cu = split_counts(union, a.min_tp)
    lines += ["", "## Union of all modalities (long/cross rule: >= %d time points = long)" % a.min_tp, "",
              f"* subjects {cu['subjects']}, time points {cu['time_points']}",
              f"* **long: {cu['long_subjects']} subjects / {cu['long_time_points']} time points; "
              f"cross: {cu['cross_subjects']} subjects / {cu['cross_time_points']} time points**",
              f"* time points per subject: {cu['tp_per_subject']}"]
    if len(mods) >= 2:
        keys = {m: set(map(tuple, per_mod[m][0].values)) for m in mods}
        both = set.intersection(*keys.values())
        lines += [f"* time points with all of {'+'.join(mods)}: {len(both)}"]
        for m in mods:
            only = keys[m] - set.union(*(keys[o] for o in mods if o != m))
            lines.append(f"* time points with {m} only: {len(only)}")
        bdf = pd.DataFrame(sorted(both), columns=["sub", "ses"])
        if len(bdf):
            cb = split_counts(bdf, a.min_tp)
            lines.append(f"* subjects with >= {a.min_tp} time points that have ALL modalities: {cb['long_subjects']} "
                         f"({cb['long_time_points']} time points)")
        for m in mods:
            lines.append(f"* {m}-longitudinal subjects (>= {a.min_tp} {m} time points): {per_mod[m][1]['long_subjects']}")
    if warn:
        lines += ["", "## Warnings", ""] + [f"* {w}" for w in warn]
    lines += ["", "Counts come from source labels only. Identity checks, failed/excluded packages and runs that cannot be "
              "organized are applied later; the organization report has the final numbers."]
    txt = "\n".join(lines)
    print(txt)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w") as f:
            f.write(txt + "\n")


if __name__ == "__main__":
    sys.exit(main())

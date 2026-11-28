#!/usr/bin/env python3
"""Merge the runs of each session into one FC matrix per atlas (per-run outputs are left untouched).

Run merging is an ANALYSIS DECISION (which runs, motion threshold, runs with different acquisitions or TR, matched
scan length across datasets): agree on it with the researcher first and record it. This tool only implements the
method once it is decided.

Method: concatenate the runs' denoised ROI time series (<run>_roi_ts_<Atlas>.csv, time x ROI) along time and take the
Pearson correlation with the per-run formula (np.corrcoef, diagonal 0, no Fisher z). The denoising step z-scored every
run on its own, so each run enters with mean 0 and unit variance (no run offsets, every volume weighs the same) and
the result does not depend on the run order. An ROI without signal gives a NaN row/column, as in the per-run FC.

usage: merge_runs_fc.py <FC_ROOT> [--out-dir DIR] [--atlases A B ...] [--include REGEX] [--max-mean-fd MM
                        --mean-fd-table CSV] [--min-runs N] [--save-ts]
  <FC_ROOT>      folder with <Atlas>/ subfolders, found at any depth (UnifiedNeuroPrep: <output>/fmri/connectivity)
  --include      regex on the run id (BOLD file stem), e.g. 'task-rest' or 'acq-1400'; default: every run
  --max-mean-fd  drop runs whose mean FD is above this (mm); needs --mean-fd-table
  --mean-fd-table  CSV with columns run_id, mean_fd (run_id = BOLD stem; _space-/_res-/_desc- parts are ignored)
  --min-runs     sessions with fewer usable runs are skipped (default 1: a single run is "merged" as itself)
Outputs (default <FC_ROOT>/merged_runs):
  <Atlas>/<sub>[_<ses>]_desc-mergedruns_fc_<Atlas>.csv   ROI x ROI, same layout as the per-run FC CSVs
  <Atlas>/<sub>[_<ses>]_desc-mergedruns_roi_ts_<Atlas>.csv   with --save-ts only (the concatenated series)
  <Atlas>/<Atlas>_FC_merged.mat   FC (Nx1 cell), subject_id, session_id, runs (';'-joined run ids), n_runs,
                                  n_timepoints, roi_labels, label_values, atlas (MATLAB v5; one variable must stay
                                  below 4 GB, use HDF5 / v7.3 for very large studies)
  merge_manifest.csv   one row per session x atlas: runs used, runs excluded (and why), volumes, mean FD per run
  merge_settings.json
Record n_timepoints in analyses: merged FC from long sessions is less noisy than single-run FC.
Rerunning recomputes everything (seconds per session); files are written to .part and renamed.
Requires numpy, pandas and scipy.
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.io as sio

# the 13 atlases bundled with UnifiedNeuroPrep (names used in its FC outputs)
DEFAULT_ATLASES = ["Schaefer100PlusSubcort35", "Schaefer100PlusSubcortTian16", "Schaefer100PlusSubcortTian32",
                   "Schaefer100PlusSubcortTian50", "Schaefer100PlusSubcortTian54", "Schaefer200", "Schaefer300",
                   "Schaefer400", "Gordon333", "Shen268", "AAL116", "AAL3v1", "Power264"]


def matlab_row_cell(values):
    arr = np.empty((1, len(values)), dtype=object)
    for i, value in enumerate(values):
        arr[0, i] = value
    return arr


def load_label_values(atlas_dirs, atlas, roi_labels):
    """Atlas label value per ROI column from the first <Atlas>_roi_labels.csv found; empty if there is none."""
    for d in atlas_dirs:
        path = d / f"{atlas}_roi_labels.csv"
        if path.exists():
            with path.open("r", newline="") as f:
                mapping = {row["roi_col"]: float(row["label_value"]) for row in csv.DictReader(f)}
            return np.array([[mapping.get(c, np.nan) for c in roi_labels]])
    return np.array([])


def entity(run_id, key):
    m = re.search(rf"(^|_){key}-([^_]+)", run_id)
    return f"{key}-{m.group(2)}" if m else ""


def fd_key(run_id):
    """mean_fd_by_run.csv run ids are confounds stems: the BOLD stem without _space-/_res-/_desc-... entities"""
    return re.split(r"_(space|res|desc)-", run_id)[0]


def load_mean_fd(path):
    if not path:
        return {}, None
    df = pd.read_csv(path)
    keys = [fd_key(str(x)) for x in df["run_id"]]
    return dict(zip(keys, pd.to_numeric(df["mean_fd"], errors="coerce"))), path


def write_csv_atomic(df, path, index):
    tmp = f"{path}.part"
    df.to_csv(tmp, index=index)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roi_dir", type=Path, help="FC root with <Atlas>/ folders at any depth")
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--atlases", nargs="+", default=DEFAULT_ATLASES)
    ap.add_argument("--include", default="")
    ap.add_argument("--max-mean-fd", type=float)
    ap.add_argument("--mean-fd-table", type=Path)
    ap.add_argument("--min-runs", type=int, default=1)
    ap.add_argument("--save-ts", action="store_true")
    a = ap.parse_args()
    out_root = a.out_dir or a.roi_dir / "merged_runs"
    out_root.mkdir(parents=True, exist_ok=True)
    fd, fd_path = load_mean_fd(a.mean_fd_table)
    if a.max_mean_fd is not None and not fd:
        sys.exit("--max-mean-fd needs --mean-fd-table (CSV with run_id, mean_fd)")
    settings = {"method": "concatenate per-run z-scored ROI time series, Pearson r, diagonal 0, no Fisher z",
                "include": a.include, "max_mean_fd": a.max_mean_fd, "min_runs": a.min_runs,
                "mean_fd_table": str(fd_path) if fd_path else None}
    (out_root / "merge_settings.json").write_text(json.dumps(settings, indent=2) + "\n")
    inc = re.compile(a.include) if a.include else None
    manifest = []
    for atlas in a.atlases:
        suffix = f"_roi_ts_{atlas}.csv"
        adirs = sorted(d for d in a.roi_dir.rglob(atlas) if d.is_dir() and out_root not in d.parents)
        files = sorted(f for d in adirs for f in d.glob(f"*{suffix}"))
        if not files:
            print(f"{atlas}: no ROI time series, skipped")
            continue
        groups = defaultdict(list)
        for f in files:
            run_id = f.name[: -len(suffix)]
            if inc and not inc.search(run_id):
                continue
            groups[(entity(run_id, "sub"), entity(run_id, "ses"))].append((run_id, f))
        oadir = out_root / atlas
        oadir.mkdir(parents=True, exist_ok=True)
        cells, subs, sess, runs_col, n_runs, n_tp = [], [], [], [], [], []
        roi_labels = None
        n_skipped = 0
        for (sub, ses), runs in sorted(groups.items()):
            used, excluded, parts = [], [], []
            for run_id, f in runs:
                mfd = fd.get(fd_key(run_id), np.nan)
                if a.max_mean_fd is not None and not (mfd <= a.max_mean_fd):
                    excluded.append(f"{run_id}(mean_fd={mfd:.3f})")
                    continue
                ts = pd.read_csv(f)
                if roi_labels is None:
                    roi_labels = list(ts.columns)
                elif list(ts.columns) != roi_labels:
                    raise ValueError(f"ROI columns differ from the first file: {f}")
                parts.append(ts.to_numpy(dtype=np.float64))
                used.append((run_id, len(ts), mfd))
            row = {"atlas": atlas, "subject_id": sub, "session_id": ses, "n_runs_found": len(runs),
                   "n_runs_used": len(used), "n_timepoints": sum(u[1] for u in used),
                   "runs_used": ";".join(u[0] for u in used), "volumes_per_run": ";".join(str(u[1]) for u in used),
                   "mean_fd_per_run": ";".join(f"{u[2]:.4f}" for u in used), "runs_excluded": ";".join(excluded),
                   "output": ""}
            if len(used) < a.min_runs:
                row["status"] = f"skipped: {len(used)} usable run(s) < --min-runs {a.min_runs}"
                manifest.append(row)
                n_skipped += 1
                continue
            cat = np.vstack(parts)
            with np.errstate(invalid="ignore", divide="ignore"):
                corr = np.corrcoef(cat.T)
            np.fill_diagonal(corr, 0.0)
            stem = "_".join(x for x in (sub, ses) if x) + "_desc-mergedruns"
            dst = oadir / f"{stem}_fc_{atlas}.csv"
            write_csv_atomic(pd.DataFrame(corr, columns=roi_labels, index=roi_labels), dst, index=True)
            if a.save_ts:
                write_csv_atomic(pd.DataFrame(cat, columns=roi_labels), oadir / f"{stem}_roi_ts_{atlas}.csv", index=False)
            row.update(status="ok", output=str(dst))
            manifest.append(row)
            cells.append(corr.astype(np.float32))
            subs.append(sub)
            sess.append(ses)
            runs_col.append(row["runs_used"])
            n_runs.append(len(used))
            n_tp.append(row["n_timepoints"])
        if cells:
            def col(values):
                arr = np.empty((len(values), 1), dtype=object)
                for i, v in enumerate(values):
                    arr[i, 0] = v
                return arr
            mat = {"FC": col(cells), "subject_id": col(subs), "session_id": col(sess), "runs": col(runs_col),
                   "n_runs": np.array(n_runs, dtype=np.int32).reshape(-1, 1),
                   "n_timepoints": np.array(n_tp, dtype=np.int32).reshape(-1, 1),
                   "roi_labels": matlab_row_cell(roi_labels), "label_values": load_label_values(adirs, atlas, roi_labels),
                   "atlas": atlas}
            tmp = oadir / f"{atlas}_FC_merged.part.mat"
            sio.savemat(str(tmp), mat, do_compression=True)
            os.replace(tmp, oadir / f"{atlas}_FC_merged.mat")
        print(f"{atlas}: {len(cells)} sessions merged ({sum(n_runs)} runs), {n_skipped} skipped -> {oadir}")
    if manifest:
        with (out_root / "merge_manifest.csv").open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(manifest[0].keys()))
            w.writeheader()
            w.writerows(manifest)
    print(f"manifest: {out_root / 'merge_manifest.csv'}")


if __name__ == "__main__":
    main()

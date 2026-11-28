#!/usr/bin/env python3
"""Check (any staged or downloaded Box package) that the confounds TSV delivered for each run is the one its ROI time series were cleaned with.

The pipeline (02_denoise_roi_fc) regresses the filtered confounds out of the ROI series, so the delivered ROI_TS must be
orthogonal to the same confounds after the same detrend + band-pass (R^2 ~1e-10 or less). A clearly larger R^2 means
the confounds table and the time series come from different fMRIPrep runs (e.g. a stale confounds cache after a rerun,
pipeline_guide lesson 95). Runs of only a few dozen time points can fail without a stale table (ExampleStudy 645 runs of
34-56 points, 2026-11-24): 21 confounds + band-pass on so few points make the test unreliable.

  confounds_orth_check.py --mat <DS>_fMRI_fmriprep_AAL116_task-rest_ROI_TS.mat --conf <confounds zip or folder> \
      --summary <DS>_fMRI_fmriprep_run_summary.csv --out orth.tsv [--runs list.txt]

Output per run: rows of ROI_TS and of the confounds after the non-steady drop, median and max R^2 over ROIs, status
(ok / MISMATCH / rows_differ / no_confounds). Exit 1 if any run is not ok.
"""
import argparse
import io
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from nilearn import signal

sys.path.insert(0, str(Path(__file__).resolve().parent))
import matio  # noqa: E402

SUFFIX = "_desc-confounds_timeseries.tsv"
R2_MAX = 1e-6


def conf_reader(src):
    src = Path(src)
    if src.is_dir():
        return lambda name: (src / name).read_bytes() if (src / name).exists() else None
    zf = zipfile.ZipFile(src)
    names = set(zf.namelist())
    return lambda name: zf.read(name) if name in names else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mat", required=True)
    ap.add_argument("--conf", required=True)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--runs", help="only these run_id values (one per line)")
    a = ap.parse_args()
    summ = pd.read_csv(a.summary).set_index("run_id")
    cols = summ["confounds_used"].iloc[0].split(",")
    only = set(Path(a.runs).read_text().split()) if a.runs else None
    read = conf_reader(a.conf)
    rows = []
    for rid, ts in matio.iter_cells(a.mat, "ROI_TS"):
        if only is not None and rid not in only:
            continue
        s = summ.loc[rid]
        name = s["confounds_file"]
        raw = read(name)
        rec = {"run_id": rid, "confounds_file": name, "ts_rows": ts.shape[0]}
        if raw is None:
            rows.append({**rec, "status": "no_confounds"})
            continue
        df = pd.read_csv(io.BytesIO(raw), sep="\t")
        n_drop = int(s["n_nonsteady_dropped"]) if s["drop_nonsteady_state"] else 0
        conf = df[[c for c in cols if c in df]].iloc[n_drop:].replace([np.inf, -np.inf], np.nan).fillna(0.0)
        rec["conf_rows"] = len(conf)
        if len(conf) != ts.shape[0]:
            rows.append({**rec, "status": "rows_differ"})
            continue
        cf = signal.clean(conf.to_numpy(float), detrend=True, standardize=None, low_pass=float(s["low_pass_hz"]),
                          high_pass=float(s["high_pass_hz"]), t_r=float(s["tr_seconds"]))
        x = np.column_stack([cf, np.ones(len(cf))])
        y = np.nan_to_num(np.asarray(ts, float))
        keep = (y ** 2).sum(0) > 0
        y = y[:, keep]
        beta, *_ = np.linalg.lstsq(x, y, rcond=None)
        r2 = ((x @ beta) ** 2).sum(0) / (y ** 2).sum(0)
        rec.update(r2_median=float(np.median(r2)), r2_max=float(r2.max()),
                   status="ok" if np.median(r2) < R2_MAX else "MISMATCH")
        rows.append(rec)
    out = pd.DataFrame(rows)
    out.to_csv(a.out, sep="\t", index=False)
    print(out["status"].value_counts().to_string())
    bad = out[out["status"] != "ok"]
    if len(bad):
        print(f"{len(bad)} runs not ok in {bad['run_id'].str.split('_task-').str[0].nunique()} sessions; "
              f"R2 median range {bad['r2_median'].min():.3g}-{bad['r2_median'].max():.3g}")
        sys.exit(1)


if __name__ == "__main__":
    main()

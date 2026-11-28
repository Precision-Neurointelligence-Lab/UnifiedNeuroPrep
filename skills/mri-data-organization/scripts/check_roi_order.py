#!/usr/bin/env python3
"""
Verify the ROI column order of fMRI data someone else processed, against reference data you processed yourself with a
known atlas file and label order (mri-data-organization skill: "data you did not process").

Idea: if column i of the test data is the same brain region as column i of the reference, the connectivity profile
of row i of the group-mean FC (its correlation with all other ROIs) is more similar to reference row i than to any
other reference row. For every pair of data sets (test vs reference, reference vs reference = positive control,
test vs test) it reports:
  * edge-wise Pearson r between the two group-mean FC matrices (upper triangle);
  * S[i,j] = corr(row i of A, row j of B) over the ROIs k not in {i, j}; identity matches by argmax per row and by
    a one-to-one assignment (Hungarian); the margin S[i,i] - max_{j!=i} S[i,j]; failing ROIs with their best match.
Limits: homologous left/right regions (e.g. cerebellar networks) have near-identical profiles, so a left/right swap
of them is NOT detectable from FC; check sides with the label table against the atlas image (centroid x).
Optional spectral check of ROI time series (--ts): a 0.01-0.1 Hz band-pass applied with TR puts the power drop in
cycles/sample at 0.1*TR; the inferred TR is a LOWER BOUND (BOLD power already falls before the cutoff): use it to show
that a low-pass exists and the protocol TR is plausible, not to measure TR.

Sources:
  NAME=mat:<file.mat>:<variable>   cell array of n x n FC (or T x n series for --ts), MATLAB v5 or v7.3 (h5py);
                                   cells with other sizes are skipped
  NAME=csv:<glob>                  per-run CSVs (FC: header + index column; TS: header only); ** recurses
Example:
  python3 check_roi_order.py --n-roi 135 \\
    --test "delivered=mat:<delivered>/FC.mat:FC" \\
    --ref "own=csv:<output>/fmri/connectivity/**/Schaefer100PlusSubcort35/*_fc_Schaefer100PlusSubcort35.csv" \\
    --ts "delivered=mat:<delivered>/ROI_TS.mat:ROI_TS" --permuted-control delivered --out <work dir>/roi_order_check
Requires numpy, pandas, scipy (h5py for v7.3 files, openpyxl for an xlsx label table). Group means of a few dozen
runs per set are enough; large .mat files need several GB of memory (run in a job on a shared cluster).
"""
import argparse
import glob
import os
import sys

import numpy as np
import pandas as pd
import scipy.io as sio
from scipy.optimize import linear_sum_assignment


def load(spec, n_roi, kind):
    name, rest = spec.split("=", 1)
    src, arg = rest.split(":", 1)
    mats, labels = [], []
    if src == "mat":
        path, var = arg.rsplit(":", 1)
        try:
            m = sio.loadmat(path, variable_names=[var], squeeze_me=True)[var]
        except NotImplementedError:  # MATLAB v7.3 = HDF5: a cell array is an array of object references
            import h5py
            with h5py.File(path, "r") as h:
                m = [np.asarray(h[ref][()]).T for ref in np.ravel(h[var][()])]
        for i, c in enumerate(m if isinstance(m, list) else np.atleast_1d(m)):
            c = np.asarray(c, dtype=float)
            ok = c.shape == (n_roi, n_roi) if kind == "fc" else (c.ndim == 2 and c.shape[1] == n_roi)
            if ok:
                mats.append(c)
                labels.append(f"{os.path.basename(path)}#{i}")
    elif src == "csv":
        for f in sorted(glob.glob(arg, recursive=True)):
            c = (pd.read_csv(f, index_col=0) if kind == "fc" else pd.read_csv(f)).values.astype(float)
            ok = c.shape == (n_roi, n_roi) if kind == "fc" else c.shape[1] == n_roi
            if ok:
                mats.append(c)
                labels.append(os.path.basename(f))
    else:
        raise SystemExit(f"unknown source {src}")
    return name, mats, labels


def mean_fc(mats):
    a = np.stack(mats)
    m = np.nanmean(a, axis=0)
    np.fill_diagonal(m, 0)
    return m


def profile_similarity(A, B):
    n = A.shape[0]
    S = np.full((n, n), np.nan)
    idx = np.arange(n)
    for i in range(n):
        for j in range(n):
            k = (idx != i) & (idx != j)
            S[i, j] = np.corrcoef(A[i, k], B[j, k])[0, 1]
    return S


def compare(nameA, A, nameB, B, names):
    iu = np.triu_indices(A.shape[0], 1)
    edge_r = np.corrcoef(A[iu], B[iu])[0, 1]
    S = profile_similarity(A, B)
    n = S.shape[0]
    am = np.nanargmax(S, axis=1)
    r, c = linear_sum_assignment(-np.nan_to_num(S, nan=-1))
    off = S.copy()
    np.fill_diagonal(off, -np.inf)
    margin = np.diag(S) - off.max(axis=1)
    per = pd.DataFrame(dict(pair=f"{nameA}_vs_{nameB}", roi=np.arange(1, n + 1), name=names, self_sim=np.diag(S),
                            best_other=off.max(axis=1), best_other_roi=off.argmax(axis=1) + 1, best_other_name=[names[j] for j in off.argmax(axis=1)],
                            margin=margin, argmax_is_self=am == np.arange(n), assignment_is_self=c == np.arange(n)))
    summ = dict(pair=f"{nameA}_vs_{nameB}", edge_r=round(edge_r, 4), argmax_self=int((am == np.arange(n)).sum()),
                assignment_self=int((c == np.arange(n)).sum()), n_roi=n,
                cortex_assign_self=int((c[:100] == np.arange(100)).sum()) if n >= 100 else np.nan,
                subcort_assign_self=int((c[100:] == np.arange(100, n)).sum()) if n > 100 else np.nan,
                median_margin=round(float(np.median(margin)), 4),
                failing=";".join(f"{i+1}->{c[i]+1}" for i in range(n) if c[i] != i))
    return summ, per


def spectrum(mats, nbins=250):
    grid = np.linspace(0, 0.5, nbins)
    acc = np.zeros(nbins)
    for x in mats:
        x = x - x.mean(axis=0)
        p = (np.abs(np.fft.rfft(x, axis=0)) ** 2).mean(axis=1)
        f = np.fft.rfftfreq(x.shape[0])
        acc += np.interp(grid, f, p / p.sum())
    return grid, acc / len(mats)


def cutoffs(grid, p):
    """low-pass edge: highest frequency where power is still >= 25% of the passband peak (filtfilt Butterworth
    gives |H|^4 = 0.25 at the cutoff); high-pass edge: lowest such frequency above 0."""
    sm = np.convolve(p, np.ones(5) / 5, mode="same")
    peak = sm[1:].max()
    above = np.where(sm >= 0.25 * peak)[0]
    return grid[above.min()], grid[above.max()]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--test", action="append", default=[])
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("--ts", action="append", default=[], help="NAME=mat|csv:... ROI series for the spectral TR check")
    ap.add_argument("--labels", help="xlsx/csv with ROI names in column order (column 'Label' or the 2nd column)")
    ap.add_argument("--n-roi", type=int, default=135)
    ap.add_argument("--tr-candidates", default="0.607,0.72,0.8,1.4,2.0,2.5,3.0")
    ap.add_argument("--permuted-control", help="name of a test set: also add a copy with a known column permutation to "
                    "show the check detects it (Schaefer100PlusSubcort35 layout, --n-roi >= 131: cerebellum L<->R blocks "
                    "101-107/108-114 swapped, hippocampus 128-131 reversed)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    names = [f"roi_{i:03d}" for i in range(1, a.n_roi + 1)]
    if a.labels:
        t = pd.read_excel(a.labels) if a.labels.endswith(("xlsx", "xls")) else pd.read_csv(a.labels)
        col = "Label" if "Label" in t.columns else t.columns[1]
        names = [str(x) for x in t[col].values[:a.n_roi]]

    sets = {}
    lines = ["# ROI order check", ""]
    for kind, specs in (("test", a.test), ("ref", a.ref)):
        for s in specs:
            nm, mats, labs = load(s, a.n_roi, "fc")
            sets[nm] = (kind, mean_fc(mats))
            lines.append(f"* {kind} `{nm}`: {len(mats)} runs with {a.n_roi}x{a.n_roi} FC")
            np.save(os.path.join(a.out, f"meanfc_{nm}.npy"), sets[nm][1])
    if a.permuted_control and a.n_roi >= 131:
        perm = np.arange(a.n_roi)
        perm[100:107], perm[107:114] = np.arange(107, 114), np.arange(100, 107)
        perm[127:131] = perm[127:131][::-1]
        M = sets[a.permuted_control][1][np.ix_(perm, perm)]
        sets[a.permuted_control + "_PERMUTED"] = ("control", M)
        lines.append(f"* control `{a.permuted_control}_PERMUTED`: columns permuted on purpose "
                     "(expected failing: 101..107<->108..114, 128<->131, 129<->130)")
    summ, pers = [], []
    keys = list(sets)
    for i, x in enumerate(keys):
        for y in keys[i + 1:]:
            s, p = compare(x, sets[x][1], y, sets[y][1], names)
            s["type"] = f"{sets[x][0]}-{sets[y][0]}"
            summ.append(s)
            pers.append(p)
    S = pd.DataFrame(summ)
    pd.concat(pers).to_csv(os.path.join(a.out, "per_roi.tsv"), sep="\t", index=False)
    S.to_csv(os.path.join(a.out, "summary.tsv"), sep="\t", index=False)
    lines += ["", "## Connectivity-profile matching (identity = column i matches reference column i)", "",
              S.to_string(index=False), ""]

    if a.ts:
        cands = [float(x) for x in a.tr_candidates.split(",")]
        rows = []
        for s in a.ts:
            nm, mats, labs = load(s, a.n_roi, "ts")
            lens = pd.Series([m.shape[0] for m in mats]).value_counts().to_dict()
            for L in sorted(set(m.shape[0] for m in mats)):
                sub = [m for m in mats if m.shape[0] == L]
                if len(sub) < 5:
                    continue
                g, p = spectrum(sub)
                lo, hi = cutoffs(g, p)
                tr_lp = hi / 0.1
                rows.append(dict(set=nm, n_timepoints=L, n_runs=len(sub), lowpass_edge_cyc_per_sample=round(hi, 4),
                                 highpass_edge_cyc_per_sample=round(lo, 4), TR_from_lowpass=round(tr_lp, 3),
                                 nearest_candidate_TR=min(cands, key=lambda c: abs(c - tr_lp))))
                np.save(os.path.join(a.out, f"spectrum_{nm}_T{L}.npy"), np.vstack([g, p]))
            lines.append(f"* ts `{nm}`: lengths {lens}")
        T = pd.DataFrame(rows)
        T.to_csv(os.path.join(a.out, "spectral_tr.tsv"), sep="\t", index=False)
        lines += ["", "## Spectral check (band-pass 0.01-0.1 Hz applied with TR -> low-pass edge at 0.1*TR cycles/sample; TR is a lower bound)", "",
                  T.to_string(index=False), ""]
    txt = "\n".join(lines)
    print(txt)
    open(os.path.join(a.out, "roi_order_check.md"), "w").write(txt + "\n")


if __name__ == "__main__":
    sys.exit(main())

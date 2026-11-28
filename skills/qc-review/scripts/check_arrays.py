#!/usr/bin/env python3
"""NaN / Inf / shape check of delivered ROI time series and connectivity matrices (fMRI FC, DWI SC, EEG features).

Rule: a missing value is allowed only as a WHOLE region without signal or coverage, i.e.
  time series (time x ROI):   an all-NaN column; every other column finite;
  square matrix (ROI x ROI):  NaN rows and columns of the same regions; every other edge finite.
Anything else is FAIL: partial NaN, any Inf, every region NaN, a non-square matrix, labels that differ between rows
and columns, a time series whose row count differs from the expected volumes (n_volumes - n_nonsteady_dropped of
the run in a run_summary.json next to or above the file), or an FC matrix whose NaN regions differ from the all-NaN
columns of the same run's time series.

Files (a folder is searched recursively):
  *_roi_ts_*.csv            time x ROI with a header row (the bundled fMRI FC step)
  *_fc_*.csv, *_sc.csv      square matrix with a header row and an index column
  *.npy                     2-D: square = matrix, otherwise time x ROI (--roi-axis 0 for ROI x time)
  *.mat                     every numeric 2-D array, also inside cell arrays (MATLAB v5 via scipy, v7.3 via h5py,
                            read back in MATLAB order); same square / time-series rule
A square time series (as many volumes as ROIs) is read as a matrix only when it is symmetric; otherwise as a time
series with --roi-axis. Other numeric arrays are only tested for Inf and NaN.

  python3 check_arrays.py <output>/fmri/connectivity [<output>/dwi/connectivity ...] [--report arrays.tsv]
Exit code 1 when anything FAILs. CSV needs only the standard library; .npy needs numpy, .mat numpy + scipy (h5py for
v7.3 files).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import re
import sys

FIELDS = ("file", "array", "status", "shape", "nan_regions", "detail")


def _float(text: str) -> float:
    text = text.strip()
    if not text or text.lower() in ("nan", "na", "n/a"):
        return math.nan
    return float(text)


def check_series(values: list[list[float]], expected: int | None = None) -> tuple[str, str, set[int]]:
    """(status, detail, all-NaN columns) of a time x ROI table."""
    rows = len(values)
    columns = len(values[0]) if rows else 0
    if not rows or not columns or any(len(row) != columns for row in values):
        return "FAIL", "empty or ragged table", set()
    if any(math.isinf(value) for row in values for value in row):
        return "FAIL", "Inf values", set()
    empty = {j for j in range(columns) if all(math.isnan(row[j]) for row in values)}
    partial = [j for j in range(columns) if j not in empty and any(math.isnan(row[j]) for row in values)]
    if len(empty) == columns:
        return "FAIL", "every region is NaN", empty
    if partial:
        return "FAIL", f"partial NaN in {len(partial)} region(s), first column {partial[0] + 1}", empty
    if expected is not None and rows != expected:
        return "FAIL", f"{rows} time points, expected {expected} (volumes minus non-steady-state)", empty
    detail = f"{len(empty)} region(s) without signal" if empty else ""
    return "OK", detail + ("" if expected is not None else "; time points not checked (no run summary)"), empty


def check_matrix(values: list[list[float]]) -> tuple[str, str, set[int]]:
    """(status, detail, NaN regions) of a square matrix."""
    n = len(values)
    if not n or any(len(row) != n for row in values):
        return "FAIL", "matrix is not square", set()
    if any(math.isinf(value) for row in values for value in row):
        return "FAIL", "Inf values", set()
    empty = {i for i in range(n) if all(math.isnan(values[i][j]) for j in range(n) if j != i)}
    if len(empty) == n:
        return "FAIL", "every region is NaN", empty
    for i in range(n):
        for j in range(n):
            if i != j and (i in empty or j in empty) != math.isnan(values[i][j]):
                return "FAIL", f"NaN outside whole rows/columns (row {i + 1}, column {j + 1})", empty
    return "OK", f"{len(empty)} region(s) without signal or coverage" if empty else "", empty


def _expected(path: Path) -> int | None:
    """Volumes kept for this run, from the nearest run_summary.json of the FC step."""
    stem = path.name.split("_roi_ts_")[0]
    for folder in list(path.parents)[:4]:
        summary = folder / "run_summary.json"
        if summary.is_file():
            try:
                rows = json.loads(summary.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            for row in rows if isinstance(rows, list) else []:
                if str(row.get("bold_file", "")).startswith(stem) and row.get("n_volumes") is not None:
                    return int(row["n_volumes"]) - int(row.get("n_nonsteady_dropped") or 0)
    return None


def check_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        table = list(csv.reader(stream))
    if not table:
        return [{"file": str(path), "status": "FAIL", "detail": "empty file"}]
    header, body = table[0], table[1:]
    if "_roi_ts_" in path.name:
        try:
            values = [[_float(value) for value in row] for row in body]
        except ValueError as exc:
            return [{"file": str(path), "status": "FAIL", "detail": f"not numeric: {exc}"}]
        status, detail, empty = check_series(values, _expected(path))
        if len(header) != (len(values[0]) if values else 0):
            status, detail = "FAIL", "header and data widths differ"
        rows = [{"file": str(path), "status": status, "shape": f"{len(values)}x{len(header)}",
                 "nan_regions": ",".join(header[j] for j in sorted(empty)), "detail": detail}]
        fc = path.with_name(path.name.replace("_roi_ts_", "_fc_"))
        if status == "OK" and fc.is_file():
            with fc.open(newline="", encoding="utf-8") as stream:
                fc_rows = list(csv.reader(stream))[1:]
            fc_empty = {fc_row[0] for i, fc_row in enumerate(fc_rows)
                        if all(math.isnan(_float(value)) for k, value in enumerate(fc_row[1:]) if k != i)}
            if fc_empty != {header[j] for j in empty}:
                rows[0].update(status="FAIL", detail="no-signal regions differ between time series and FC")
        return rows
    labels = header[1:]
    if [row[0] for row in body] != labels:
        return [{"file": str(path), "status": "FAIL", "detail": "row and column labels differ"}]
    try:
        values = [[_float(value) for value in row[1:]] for row in body]
    except ValueError as exc:
        return [{"file": str(path), "status": "FAIL", "detail": f"not numeric: {exc}"}]
    status, detail, empty = check_matrix(values)
    return [{"file": str(path), "status": status, "shape": f"{len(values)}x{len(labels)}",
             "nan_regions": ",".join(labels[i] for i in sorted(empty)), "detail": detail}]


def check_array(path: Path, name: str, array, roi_axis: int) -> dict:
    import numpy as np
    row = {"file": str(path), "array": name, "shape": "x".join(map(str, array.shape))}
    if not np.issubdtype(array.dtype, np.floating):
        return {**row, "status": "OK", "detail": "integer array"}
    if array.ndim != 2:
        bad = int(np.isnan(array).sum() + np.isinf(array).sum())
        return {**row, "status": "FAIL" if bad else "OK", "detail": f"{bad} NaN/Inf values" if bad else ""}
    square = array.shape[0] == array.shape[1]
    symmetric = square and np.allclose(np.nan_to_num(array), np.nan_to_num(array.T), atol=1e-6)
    if symmetric:
        status, detail, empty = check_matrix(array.tolist())
    else:
        series = array if roi_axis == 1 else array.T
        status, detail, empty = check_series(series.tolist())
        detail = detail.replace("; time points not checked (no run summary)", "")
        if square:
            detail = (detail + "; " if detail else "") + "square time series: orientation taken from --roi-axis"
    return {**row, "status": status, "nan_regions": ",".join(str(i + 1) for i in sorted(empty)), "detail": detail}


def _mat_arrays(path: Path):
    """(name, array in MATLAB order) for every numeric array of a .mat file."""
    import numpy as np
    try:
        from scipy.io import loadmat
        data = loadmat(path)
    except NotImplementedError:  # MATLAB v7.3 = HDF5
        import h5py
        with h5py.File(path, "r") as handle:
            found = []

            def visit(name, item):
                if isinstance(item, h5py.Dataset):
                    if item.dtype.kind in "fiu":
                        found.append((name, np.asarray(item).T))
                    elif item.dtype == h5py.ref_dtype:
                        for index, ref in np.ndenumerate(item[()]):
                            target = handle[ref]
                            if isinstance(target, h5py.Dataset) and target.dtype.kind in "fiu":
                                found.append((f"{name}{list(index)}", np.asarray(target).T))
            handle.visititems(visit)
            return [(name, array) for name, array in found if not name.startswith("#refs#")]
    found = []

    def walk(name, value):
        if isinstance(value, np.ndarray) and value.dtype == object:
            for index, item in np.ndenumerate(value):
                walk(f"{name}{list(index)}", item)
        elif isinstance(value, np.ndarray) and value.dtype.kind in "fiu":
            found.append((name, value))
    for key, value in data.items():
        if not key.startswith("__"):
            walk(key, value)
    return found


def check_path(path: Path, roi_axis: int = 1) -> list[dict]:
    try:
        if path.suffix == ".csv":
            return check_csv(path)
        if path.suffix == ".npy":
            import numpy as np
            return [check_array(path, "", np.load(path), roi_axis)]
        if path.suffix == ".mat":
            rows = [check_array(path, name, array, roi_axis) for name, array in _mat_arrays(path)]
            return rows or [{"file": str(path), "status": "FAIL", "detail": "no numeric arrays"}]
    except (OSError, ValueError, ImportError) as exc:
        return [{"file": str(path), "status": "FAIL", "detail": f"unreadable: {exc}"}]
    return []


WANTED = re.compile(r"(_roi_ts_.*|_fc_.*|_sc)\.csv$|\.(npy|mat)$")


def files(paths: list[Path]) -> list[Path]:
    result = []
    for path in paths:
        if path.is_dir():
            result.extend(sorted(item for item in path.rglob("*") if item.is_file() and WANTED.search(item.name)))
        elif path.is_file():
            result.append(path)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--report", type=Path, help="TSV with one row per file / array")
    parser.add_argument("--roi-axis", type=int, choices=(0, 1), default=1,
                        help="ROI axis of non-square .npy/.mat time series (default 1: time x ROI)")
    args = parser.parse_args(argv)
    rows = [row for path in files(args.paths) for row in check_path(path, args.roi_axis)]
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        with args.report.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS, delimiter="\t", lineterminator="\n")
            writer.writeheader()
            writer.writerows({field: row.get(field, "") for field in FIELDS} for row in rows)
    failed = [row for row in rows if row["status"] == "FAIL"]
    for row in failed:
        print(f"FAIL {row['file']} {row.get('array', '')} {row.get('detail', '')}".rstrip())
    with_empty = sum(1 for row in rows if row["status"] == "OK" and row.get("nan_regions"))
    print(f"{len(rows)} checked, {len(failed)} FAIL, {with_empty} OK with whole no-signal regions")
    return 1 if failed or not rows else 0


if __name__ == "__main__":
    sys.exit(main())

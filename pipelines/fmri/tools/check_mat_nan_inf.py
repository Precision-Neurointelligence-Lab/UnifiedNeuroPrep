#!/usr/bin/env python3
"""Report NaN/Inf values in .mat files (e.g. the aggregated FC). Exit code 2 if any are found.

Usage: python check_mat_nan_inf.py $ROI_DIR/aggregate_ROI_FC --report nan_inf_report.csv
"""
import argparse
import csv
from pathlib import Path
from typing import Any, Dict, Iterable, List

import numpy as np

import matio  # tools/matio.py (same folder)


def iter_numeric_arrays(obj: Any, prefix: str) -> Iterable[tuple[str, np.ndarray]]:
    if isinstance(obj, np.ndarray):
        if obj.dtype == object:
            for idx, item in np.ndenumerate(obj):
                yield from iter_numeric_arrays(item, f"{prefix}{idx}")
        elif np.issubdtype(obj.dtype, np.number):
            yield prefix, obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            if key.startswith("__"):
                continue
            yield from iter_numeric_arrays(value, f"{prefix}.{key}" if prefix else key)


def check_mat(path: Path) -> List[Dict[str, object]]:
    print(f"Checking {path}", flush=True)
    mat = matio.load_any(path)   # MATLAB v5 or v7.3
    rows: List[Dict[str, object]] = []
    found = False
    for name, arr in iter_numeric_arrays(mat, ""):
        found = True
        nan_count = int(np.isnan(arr).sum()) if np.issubdtype(arr.dtype, np.floating) else 0
        inf_count = int(np.isinf(arr).sum()) if np.issubdtype(arr.dtype, np.floating) else 0
        if nan_count or inf_count:
            rows.append(
                {
                    "file": str(path),
                    "array": name,
                    "shape": "x".join(map(str, arr.shape)),
                    "dtype": str(arr.dtype),
                    "nan_count": nan_count,
                    "inf_count": inf_count,
                }
            )
    if not found:
        rows.append(
            {
                "file": str(path),
                "array": "",
                "shape": "",
                "dtype": "",
                "nan_count": "",
                "inf_count": "",
                "note": "no numeric arrays found",
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    bad_rows: List[Dict[str, object]] = []
    checked = 0
    for root in args.paths:
        mats = sorted(root.rglob("*.mat")) if root.is_dir() else [root]
        for mat_path in mats:
            checked += 1
            bad_rows.extend(check_mat(mat_path))

    args.report.parent.mkdir(parents=True, exist_ok=True)
    fields = ["file", "array", "shape", "dtype", "nan_count", "inf_count", "note"]
    with args.report.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in bad_rows:
            writer.writerow({field: row.get(field, "") for field in fields})

    print(f"Checked {checked} .mat files", flush=True)
    print(f"Problem rows: {len([r for r in bad_rows if r.get('nan_count') or r.get('inf_count')])}", flush=True)
    print(f"Report: {args.report}", flush=True)
    if any(r.get("nan_count") or r.get("inf_count") for r in bad_rows):
        raise SystemExit(2)


if __name__ == "__main__":
    main()

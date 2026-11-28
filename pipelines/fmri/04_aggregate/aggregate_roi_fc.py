#!/usr/bin/env python3
"""Aggregate ROI time series and FC CSV files into one MATLAB .mat per atlas.

Output structure:
  <output_dir>/manifest.csv
  <output_dir>/<AtlasName>/<AtlasName>_FC.mat
    - FC:          cell array (Nx1), each cell is an ROI x ROI matrix
    - subject_id:  cell array (Nx1), e.g. 'sub-XXX'
    - run_id:      cell array (Nx1), full BIDS-like run label
    - source_file: cell array (Nx1), source CSV path
    - roi_labels:  cell array (1xR), ROI column labels
    - label_values: 1xR atlas label value of each ROI column (e.g. AAL116 roi_001 = 2001)
  <output_dir>/<AtlasName>/<AtlasName>_ROI_TS.mat
    - ROI_TS:      cell array (Nx1), each cell is time x ROI
    - subject_id, run_id, source_file, roi_labels, n_timepoints

Usage:
  python aggregate_roi_fc.py <roi_root> [output_dir]
"""

import argparse
import csv
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import scipy.io as sio


# Atlas list comes from the extraction step so the two never drift apart.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "02_denoise_roi_fc"))
from denoise_roi_fc import ATLAS_FILES  # noqa: E402

DEFAULT_ATLASES = list(ATLAS_FILES)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Aggregate ROI time-series and FC CSV files by atlas."
    )
    p.add_argument(
        "roi_root",
        type=Path,
        help="ROI signal root directory ($ROI_DIR).",
    )
    p.add_argument(
        "output_dir",
        nargs="?",
        type=Path,
        default=None,
        help="Output directory. Default: <roi_root>/aggregate_ROI_FC",
    )
    p.add_argument(
        "--kinds",
        choices=["fc", "roi-ts", "both"],
        default="both",
        help="Which outputs to aggregate. Default: both",
    )
    p.add_argument(
        "--atlases",
        nargs="+",
        default=DEFAULT_ATLASES,
        help="Atlas names to aggregate. Default: every atlas in 02_denoise_roi_fc/denoise_roi_fc.py.",
    )
    p.add_argument(
        "--dtype",
        choices=["float32", "float64"],
        default="float32",
        help="Numeric dtype stored in .mat files. Default: float32 to reduce size.",
    )
    p.add_argument(
        "--no-compression",
        action="store_true",
        help="Disable scipy savemat compression.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Debug only: aggregate at most this many runs per atlas.",
    )
    # MATLAB v7.3 (HDF5) for every dataset since 2026-10-31 (lab decision: one format; v5 caps one variable at 4 GB,
    # e.g. ExampleStudy Schaefer400 FC ~7 GB, and v7.3 lets a data loader read one run without loading the file). Same
    # variables, cells and dtypes in both formats (checked in MATLAB R2020a). --mat-format 5 still writes the old one.
    p.add_argument(
        "--mat-format",
        choices=["5", "7.3"],
        default="7.3",
        help="MATLAB file format: 7.3 (HDF5, default) or 5 (scipy; variables must stay below 4 GB).",
    )
    p.add_argument(
        "--manifest-name",
        default="manifest.csv",
        help="Manifest file name (use one per job when atlases/kinds run as parallel jobs).",
    )
    return p.parse_args()


def read_header(path: Path) -> List[str]:
    with path.open("r", newline="") as f:
        return next(csv.reader(f))


def load_roi_ts_csv(path: Path, dtype: np.dtype) -> Tuple[np.ndarray, List[str]]:
    roi_labels = read_header(path)
    data = np.genfromtxt(str(path), delimiter=",", skip_header=1, dtype=dtype)
    if data.ndim == 1:
        data = data.reshape(1, -1)
    return data, roi_labels


def load_fc_csv(path: Path, dtype: np.dtype) -> Tuple[np.ndarray, List[str]]:
    header = read_header(path)
    roi_labels = header[1:]
    usecols = tuple(range(1, len(header)))
    data = np.genfromtxt(
        str(path),
        delimiter=",",
        skip_header=1,
        usecols=usecols,
        dtype=dtype,
    )
    if data.ndim == 1:
        data = data.reshape(1, -1)
    return data, roi_labels


def parse_run_info(path: Path, atlas: str, kind: str) -> Dict[str, str]:
    suffix = f"_roi_ts_{atlas}.csv" if kind == "roi-ts" else f"_fc_{atlas}.csv"
    run_id = path.name
    if run_id.endswith(suffix):
        run_id = run_id[: -len(suffix)]

    subject_match = re.search(r"(^|_)sub-([^_]+)", run_id)
    session_match = re.search(r"(^|_)ses-([^_]+)", run_id)
    task_match = re.search(r"(^|_)task-([^_]+)", run_id)
    dir_match = re.search(r"(^|_)dir-([^_]+)", run_id)
    run_match = re.search(r"(^|_)run-([^_]+)", run_id)

    subject_id = f"sub-{subject_match.group(2)}" if subject_match else ""
    session_id = f"ses-{session_match.group(2)}" if session_match else ""

    return {
        "atlas": atlas,
        "kind": kind,
        "subject_id": subject_id,
        "session_id": session_id,
        "task": f"task-{task_match.group(2)}" if task_match else "",
        "direction": f"dir-{dir_match.group(2)}" if dir_match else "",
        "run": f"run-{run_match.group(2)}" if run_match else "",
        "run_id": run_id,
        "source_file": str(path),
    }


def matlab_cell(values: Sequence[object]) -> np.ndarray:
    arr = np.empty((len(values), 1), dtype=object)
    for i, value in enumerate(values):
        arr[i, 0] = value
    return arr


def matlab_row_cell(values: Sequence[str]) -> np.ndarray:
    arr = np.empty((1, len(values)), dtype=object)
    for i, value in enumerate(values):
        arr[0, i] = value
    return arr


def load_label_values(atlas_dir: Path, atlas: str, roi_labels: List[str]) -> np.ndarray:
    """Atlas label value per ROI column (from <Atlas>_roi_labels.csv); empty if that file is missing."""
    path = atlas_dir / f"{atlas}_roi_labels.csv"
    if not path.exists():
        return np.array([])
    with path.open("r", newline="") as f:
        mapping = {row["roi_col"]: float(row["label_value"]) for row in csv.DictReader(f)}
    return np.array([[mapping.get(c, np.nan) for c in roi_labels]])


def discover_files(atlas_dir: Path, atlas: str, kind: str) -> List[Path]:
    pattern = f"*_roi_ts_{atlas}.csv" if kind == "roi-ts" else f"*_fc_{atlas}.csv"
    return sorted(atlas_dir.glob(pattern))


def run_stem(path: Path, atlas: str, kind: str) -> str:
    suffix = f"_roi_ts_{atlas}.csv" if kind == "roi-ts" else f"_fc_{atlas}.csv"
    return path.name[: -len(suffix)]


def common_runs(roi_root: Path, atlases: List[str], kinds: List[str]) -> set:
    """The runs that have every output (each atlas, each kind) at the start, listed ONCE before any .mat is written.

    Every atlas then aggregates exactly these runs in the same order. Listing the folder per atlas while sessions were
    still finishing gave atlas files with different runs (ExampleStudy 2026-11-14: step 4 ran 5.5 h, AAL116 and AAL3v1 differed,
    so the Box index refused them). Runs not complete in every atlas yet are left for the next aggregation."""
    sets = []
    for atlas in atlases:
        if not (roi_root / atlas).is_dir():
            continue
        for kind in kinds:
            sets.append({run_stem(f, atlas, kind) for f in discover_files(roi_root / atlas, atlas, kind)})
    if not sets:
        return set()
    common, union = set.intersection(*sets), set.union(*sets)
    left = sorted(union - common)
    print(f"RUNS: {len(common)} in every atlas and kind; {len(left)} not complete in all of them (left for the next run)")
    for r in left[:20]:
        print(f"  not in every atlas yet: {r}")
    return common


def write_manifest(output_dir: Path, rows: Iterable[Dict[str, object]], name: str = "manifest.csv") -> None:
    fields = [
        "atlas",
        "kind",
        "subject_id",
        "session_id",
        "task",
        "direction",
        "run",
        "run_id",
        "n_rows",
        "n_rois",
        "source_file",
    ]
    manifest = output_dir / name
    with manifest.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})
    print(f"Wrote manifest: {manifest}")


def aggregate_kind(
    roi_root: Path,
    output_dir: Path,
    atlas: str,
    kind: str,
    dtype: np.dtype,
    do_compression: bool,
    limit: int,
    mat_format: str = "7.3",
    runs: Optional[set] = None,
) -> List[Dict[str, object]]:
    atlas_dir = roi_root / atlas
    if not atlas_dir.is_dir():
        print(f"WARNING: atlas directory not found, skipping: {atlas_dir}")
        return []

    files = discover_files(atlas_dir, atlas, kind)
    if runs is not None:
        files = [f for f in files if run_stem(f, atlas, kind) in runs]
    if limit > 0:
        files = files[:limit]
    if not files:
        print(f"WARNING: no {kind} files found for {atlas}")
        return []

    var_name = "ROI_TS" if kind == "roi-ts" else "FC"
    loader = load_roi_ts_csv if kind == "roi-ts" else load_fc_csv

    data_cells = np.empty((len(files), 1), dtype=object)
    subject_ids = np.empty((len(files), 1), dtype=object)
    run_ids = np.empty((len(files), 1), dtype=object)
    source_files = np.empty((len(files), 1), dtype=object)
    n_timepoints = np.zeros((len(files), 1), dtype=np.int32)
    manifest_rows: List[Dict[str, object]] = []
    roi_labels: List[str] = []
    shape_str = "?"

    print(f"{atlas}/{kind}: loading {len(files)} files")
    for i, path in enumerate(files):
        matrix, labels = loader(path, dtype)
        if not roi_labels:
            roi_labels = labels
            shape_str = f"{matrix.shape[0]}x{matrix.shape[1]}"
        elif labels != roi_labels:
            raise ValueError(f"ROI labels differ from first file: {path}")

        info = parse_run_info(path, atlas, kind)
        info["n_rows"] = int(matrix.shape[0])
        info["n_rois"] = int(matrix.shape[1])

        data_cells[i, 0] = matrix
        subject_ids[i, 0] = info["subject_id"]
        run_ids[i, 0] = info["run_id"]
        source_files[i, 0] = str(path)
        n_timepoints[i, 0] = matrix.shape[0]
        manifest_rows.append(info)

        if (i + 1) % 500 == 0:
            print(f"  loaded {i + 1}/{len(files)}")

    atlas_out = output_dir / atlas
    atlas_out.mkdir(parents=True, exist_ok=True)
    out_file = atlas_out / f"{atlas}_{var_name}.mat"

    mat = {
        var_name: data_cells,
        "label_values": load_label_values(atlas_dir, atlas, roi_labels),
        "subject_id": subject_ids,
        "run_id": run_ids,
        "source_file": source_files,
        "roi_labels": matlab_row_cell(roi_labels),
        "atlas": atlas,
    }
    if kind == "roi-ts":
        mat["n_timepoints"] = n_timepoints

    if mat_format == "7.3":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import matio  # MATLAB v7.3 (HDF5) writer shared by steps 4 and 6; same variables, cells and dtypes as v5
        matio.save_v73(out_file, mat)
    else:
        sio.savemat(str(out_file), mat, do_compression=do_compression)
    print(f"  {atlas}/{kind}: {len(files)} runs, first matrix {shape_str} -> {out_file}")
    return manifest_rows


def main() -> None:
    args = parse_args()
    roi_root = args.roi_root
    output_dir = args.output_dir or roi_root / "aggregate_ROI_FC"
    dtype = np.dtype(args.dtype)
    do_compression = not args.no_compression

    if not roi_root.is_dir():
        raise FileNotFoundError(f"ROI root not found: {roi_root}")
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"ROI_ROOT={roi_root}")
    print(f"OUTPUT_DIR={output_dir}")
    print(f"KINDS={args.kinds}")
    print(f"ATLASES={','.join(args.atlases)}")
    print(f"DTYPE={dtype}")
    print(f"COMPRESSION={int(do_compression)}")

    kinds = ["fc", "roi-ts"] if args.kinds == "both" else [args.kinds]
    all_rows: List[Dict[str, object]] = []
    runs = common_runs(roi_root, args.atlases, kinds)
    for atlas in args.atlases:
        for kind in kinds:
            rows = aggregate_kind(
                roi_root=roi_root,
                output_dir=output_dir,
                atlas=atlas,
                kind=kind,
                dtype=dtype,
                do_compression=do_compression,
                limit=args.limit,
                mat_format=args.mat_format,
                runs=runs,
            )
            all_rows.extend(rows)

    write_manifest(output_dir, all_rows, args.manifest_name)
    print(f"Done. Output saved to: {output_dir}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)

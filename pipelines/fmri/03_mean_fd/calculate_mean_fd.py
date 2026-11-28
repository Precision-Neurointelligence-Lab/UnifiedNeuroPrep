#!/usr/bin/env python3
"""Mean framewise displacement (FD) for every fMRIPrep run, straight from the confounds TSVs.

Outputs:
  <output_dir>/mean_fd_by_run.csv
  <output_dir>/mean_fd_by_subject.csv
  <output_dir>/mean_fd_overall_summary.txt

The run-level table is computed directly from fMRIPrep
*_desc-confounds_timeseries.tsv files using the framewise_displacement column.

--keep-missing (set by mean_fd.sbatch when $DATA_ROOT/DELETED_local_tars.txt exists, i.e. free_local has deleted the
local fMRIPrep output after the Box upload): rows of the existing mean_fd_by_run.csv whose confounds TSV is gone are
kept as they are, so a later rerun of this step (e.g. after one session was reprocessed) updates only the runs that
are on disk again instead of shrinking the table to them.

--confounds-zip <Box package>/rest_<DS>_fMRI_fmriprep/<DS>_fMRI_fmriprep_confounds_timeseries.zip: read the confounds
TSVs from the package's confounds zip instead of the fMRIPrep folder (for a dataset whose local fMRIPrep output was
freed: rebuilds the full table; confounds_file then reads <zip>:<member>).
"""

import argparse
import csv
import math
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Calculate mean FD for all fMRIPrep runs."
    )
    p.add_argument(
        "--data-root",
        type=Path,
        help="fMRIPrep root containing sub-* folders (not needed with --confounds-zip).",
    )
    p.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Output directory.",
    )
    p.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Debug only: process at most this many confounds TSV files.",
    )
    p.add_argument(
        "--confounds-zip",
        type=Path,
        help="Read the confounds TSVs from this zip (flat member names) instead of --data-root.",
    )
    p.add_argument(
        "--keep-missing",
        action="store_true",
        help="Keep rows of the existing mean_fd_by_run.csv whose confounds TSV no longer exists (after free_local).",
    )
    return p.parse_args()


def kept_rows(run_csv: Path, recomputed: set) -> List[Dict[str, object]]:
    """Rows of an existing run table whose confounds file is gone and whose run was not recomputed now."""
    if not run_csv.is_file():
        return []
    rows: List[Dict[str, object]] = []
    with run_csv.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("run_id") in recomputed or Path(row.get("confounds_file", "")).is_file():
                continue
            try:
                row["mean_fd"] = float(row["mean_fd"])
            except (TypeError, ValueError):
                row["mean_fd"] = float("nan")
            rows.append(row)
    return rows


def parse_bids_entities(path: Path) -> Dict[str, str]:
    stem = path.name.replace("_desc-confounds_timeseries.tsv", "")
    entities = {
        "subject_id": "",
        "session_id": "",
        "task": "",
        "direction": "",
        "run": "",
        "run_id": stem,
    }
    patterns = {
        "subject_id": r"(^|_)sub-([^_]+)",
        "session_id": r"(^|_)ses-([^_]+)",
        "task": r"(^|_)task-([^_]+)",
        "direction": r"(^|_)dir-([^_]+)",
        "run": r"(^|_)run-([^_]+)",
    }
    prefixes = {
        "subject_id": "sub-",
        "session_id": "ses-",
        "task": "task-",
        "direction": "dir-",
        "run": "run-",
    }
    for key, pattern in patterns.items():
        match = re.search(pattern, stem)
        if match:
            entities[key] = prefixes[key] + match.group(2)
    return entities


def iter_confounds(data_root: Path) -> Iterable[Path]:
    # Any depth below sub-*: func/, ses-*/func/, or a flat subject folder.
    for sub_dir in sorted(data_root.glob("sub-*")):
        if sub_dir.is_dir():
            yield from sorted(sub_dir.rglob("*_desc-confounds_timeseries.tsv"))


def safe_float(value: str) -> Optional[float]:
    value = value.strip()
    if not value or value.lower() in {"n/a", "na", "nan"}:
        return None
    try:
        out = float(value)
    except ValueError:
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def mean_fd_from_confounds(path: Path) -> Tuple[float, int, int]:
    with path.open("r", newline="") as f:
        header = f.readline().rstrip("\n").split("\t")
        if "framewise_displacement" not in header:
            raise ValueError("Missing framewise_displacement column")
        fd_idx = header.index("framewise_displacement")

        total = 0.0
        n_valid = 0
        n_rows = 0
        for line in f:
            n_rows += 1
            fields = line.rstrip("\n").split("\t")
            value = safe_float(fields[fd_idx] if fd_idx < len(fields) else "")
            if value is None:
                continue
            total += value
            n_valid += 1

    mean_fd = total / n_valid if n_valid else float("nan")
    return mean_fd, n_valid, n_rows


def write_csv(path: Path, rows: List[Dict[str, object]], fields: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # temporary file + rename (2026-11-14): with --keep-missing the next run reads this table back, so a kill while
    # writing must not leave it cut short
    tmp = path.with_name(f"{path.name}.part.{os.getpid()}")
    with tmp.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})
    os.replace(tmp, path)


def summarize_subjects(run_rows: List[Dict[str, object]]) -> List[Dict[str, object]]:
    grouped: Dict[str, List[float]] = defaultdict(list)
    sessions: Dict[str, set] = defaultdict(set)
    for row in run_rows:
        subject = str(row["subject_id"])
        mean_fd = row["mean_fd"]
        if isinstance(mean_fd, float) and not math.isnan(mean_fd):
            grouped[subject].append(mean_fd)
        if row.get("session_id"):
            sessions[subject].add(str(row["session_id"]))

    subject_rows = []
    for subject in sorted(grouped):
        values = grouped[subject]
        subject_rows.append(
            {
                "subject_id": subject,
                "n_sessions": len(sessions[subject]),
                "n_runs": len(values),
                "mean_fd_across_runs": sum(values) / len(values) if values else float("nan"),
                "min_run_mean_fd": min(values) if values else float("nan"),
                "max_run_mean_fd": max(values) if values else float("nan"),
            }
        )
    return subject_rows


def write_overall_summary(path: Path, run_rows: List[Dict[str, object]], subject_rows: List[Dict[str, object]]) -> None:
    values = [
        row["mean_fd"]
        for row in run_rows
        if isinstance(row.get("mean_fd"), float) and not math.isnan(row["mean_fd"])
    ]
    failed = [row for row in run_rows if row.get("status") != "ok"]
    lines = [
        f"n_subjects={len(subject_rows)}",
        f"n_runs={len(run_rows)}",
        f"n_runs_with_valid_fd={len(values)}",
        f"n_failed_runs={len(failed)}",
    ]
    if values:
        sorted_values = sorted(values)
        lines.extend(
            [
                f"overall_run_mean_fd={sum(values) / len(values):.8f}",
                f"min_run_mean_fd={min(values):.8f}",
                f"median_run_mean_fd={sorted_values[len(sorted_values) // 2]:.8f}",
                f"max_run_mean_fd={max(values):.8f}",
            ]
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    args = parse_args()
    tmp_root = None
    if args.confounds_zip:
        import shutil
        import tempfile
        import zipfile
        args.output_dir.mkdir(parents=True, exist_ok=True)
        tmp_root = Path(tempfile.mkdtemp(prefix="confounds_zip_", dir=args.output_dir))
        with zipfile.ZipFile(args.confounds_zip) as z:
            for m in z.namelist():
                if not m.endswith("_desc-confounds_timeseries.tsv"):
                    continue
                e = parse_bids_entities(Path(m))
                d = tmp_root / e["subject_id"] / (e["session_id"] or "") / "func"
                d.mkdir(parents=True, exist_ok=True)
                (d / Path(m).name).write_bytes(z.read(m))
        args.data_root = tmp_root
    if args.data_root is None or not args.data_root.is_dir():
        raise FileNotFoundError(f"Data root not found: {args.data_root}")

    confounds = list(iter_confounds(args.data_root))
    if args.limit > 0:
        confounds = confounds[: args.limit]
    run_csv = args.output_dir / "mean_fd_by_run.csv"
    if not confounds and not (args.keep_missing and run_csv.is_file()):
        raise RuntimeError(f"No confounds TSV files found under {args.data_root}")

    run_rows: List[Dict[str, object]] = []
    print(f"Found {len(confounds)} confounds TSV files")
    for i, path in enumerate(confounds, start=1):
        info = parse_bids_entities(path)
        row: Dict[str, object] = {
            **info,
            "mean_fd": float("nan"),
            "n_valid_fd": 0,
            "n_timepoints": 0,
            "confounds_file": str(path),
            "status": "ok",
            "error": "",
        }
        try:
            mean_fd, n_valid, n_rows = mean_fd_from_confounds(path)
            row["mean_fd"] = mean_fd
            row["n_valid_fd"] = n_valid
            row["n_timepoints"] = n_rows
        except Exception as e:
            row["status"] = "failed"
            row["error"] = str(e)
        run_rows.append(row)
        if i % 500 == 0:
            print(f"  processed {i}/{len(confounds)}", flush=True)

    if args.keep_missing:
        old = kept_rows(run_csv, {str(r["run_id"]) for r in run_rows})
        print(f"Kept {len(old)} rows of {run_csv} whose confounds TSV is no longer on disk (--keep-missing)")
        run_rows = sorted(old + run_rows, key=lambda r: (str(r["subject_id"]), str(r["session_id"]), str(r["run_id"])))

    if tmp_root is not None:
        for r in run_rows:
            if str(r["confounds_file"]).startswith(str(tmp_root)):
                r["confounds_file"] = f"{args.confounds_zip}:{Path(str(r['confounds_file'])).name}"
        shutil.rmtree(tmp_root, ignore_errors=True)
    subject_rows = summarize_subjects(run_rows)

    run_fields = [
        "subject_id",
        "session_id",
        "task",
        "direction",
        "run",
        "run_id",
        "mean_fd",
        "n_valid_fd",
        "n_timepoints",
        "confounds_file",
        "status",
        "error",
    ]
    subject_fields = [
        "subject_id",
        "n_sessions",
        "n_runs",
        "mean_fd_across_runs",
        "min_run_mean_fd",
        "max_run_mean_fd",
    ]

    args.output_dir.mkdir(parents=True, exist_ok=True)
    subject_csv = args.output_dir / "mean_fd_by_subject.csv"
    summary_txt = args.output_dir / "mean_fd_overall_summary.txt"

    write_csv(run_csv, run_rows, run_fields)
    write_csv(subject_csv, subject_rows, subject_fields)
    write_overall_summary(summary_txt, run_rows, subject_rows)

    print(f"Wrote run-level FD: {run_csv} ({len(run_rows)} rows)")
    print(f"Wrote subject-level FD: {subject_csv} ({len(subject_rows)} rows)")
    print(f"Wrote overall summary: {summary_txt}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Run denoise_roi_fc on one chunk of a subject list (one Slurm array task).

Writes <summary-dir>/mean_fd_summary_job<NN>.csv (one row per run, incl. failures) and
failures_job<NN>.csv; exits non-zero if any run failed.
"""

import argparse
import os
from pathlib import Path
from typing import List

import pandas as pd

import denoise_roi_fc as pipeline


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--subject-list", type=Path, required=True, help="One subject per line (with or without sub-).")
    p.add_argument("--fmriprep-dir", type=Path, required=True)
    p.add_argument("--atlas-dir", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--summary-dir", type=Path, required=True)
    p.add_argument("--atlases", nargs="+", default=None, help="Subset of atlas names (default: all).")
    p.add_argument("--task-id", type=int, required=True, help="0-based chunk index (SLURM_ARRAY_TASK_ID).")
    p.add_argument("--n-tasks", type=int, required=True, help="Total number of chunks.")
    return p.parse_args()


def load_subject_dirs(subject_list: Path, fmriprep_dir: Path) -> List[Path]:
    dirs = []
    for line in subject_list.read_text(encoding="utf-8").splitlines():
        x = line.strip()
        if not x or x.startswith("#"):
            continue
        d = fmriprep_dir / (x if x.startswith("sub-") else f"sub-{x}")
        if d.is_dir():
            dirs.append(d)
        else:
            print(f"[WARN] missing subject folder, skipping: {d}")
    return sorted(dirs)


def split_chunk(items: List[Path], task_id: int, n_tasks: int) -> List[Path]:
    n_tasks = max(1, min(n_tasks, len(items)))
    if not 0 <= task_id < n_tasks:
        return []
    base, rem = divmod(len(items), n_tasks)
    start = task_id * base + min(task_id, rem)
    return items[start:start + base + (task_id < rem)]


def main() -> None:
    args = parse_args()
    atlas_paths = pipeline.resolve_atlases(args.atlas_dir, args.atlases)
    subject_dirs = load_subject_dirs(args.subject_list, args.fmriprep_dir)
    if not subject_dirs:
        raise RuntimeError(f"No valid subject folders found in {args.subject_list}")
    chunk = split_chunk(subject_dirs, args.task_id, args.n_tasks)
    if not chunk:
        print(f"[INFO] Task {args.task_id}: no subjects assigned ({len(subject_dirs)} subjects).")
        return

    pipeline.check_settings(args.out_dir)
    args.summary_dir.mkdir(parents=True, exist_ok=True)
    print(f"Task {args.task_id}: {len(chunk)} of {len(subject_dirs)} subjects; atlases: {', '.join(atlas_paths)}")

    summary_csv = args.summary_dir / f"mean_fd_summary_job{args.task_id:04d}.csv"
    fail_csv = args.summary_dir / f"failures_job{args.task_id:04d}.csv"

    def write_tables():
        # after every run, through a temporary file + rename (2026-11-14): a task that hit its time limit used to leave
        # no summary at all (written only at the end), so the runs it had finished got no row in roi_run_summary.csv,
        # and make_roi_subjects.py never listed them again because their CSVs existed
        for df, f in ((pd.DataFrame(rows), summary_csv), (pd.DataFrame(fails), fail_csv)):
            tmp = f.with_name(f"{f.name}.part.{os.getpid()}")
            df.to_csv(tmp, index=False)
            os.replace(tmp, f)

    rows, fails = [], []
    for subject_dir in chunk:
        subject = subject_dir.name
        bolds = pipeline.bold_files_for_subject(subject_dir)
        if not bolds:
            bolds = [None]
        print(f"[INFO] {subject}: {len(bolds)} runs")
        for bold in bolds:
            try:
                if bold is None:
                    raise FileNotFoundError("No preprocessed BOLD found")
                row = pipeline.extract_one_run_all_atlases(bold, atlas_paths, args.out_dir)
                row.update(subject=subject, status="ok", error="")
            except Exception as e:  # keep going; failures are reported at the end
                row = {"subject": subject, "bold_file": bold.name if bold else None,
                       "bold_path": str(bold) if bold else None, "mean_fd": float("nan"),
                       "status": "failed", "error": str(e)}
                fails.append(row)
                print(f"[ERROR] {subject} {row['bold_file']}: {e}")
            rows.append(row)
            write_tables()

    write_tables()
    print(f"[INFO] wrote {summary_csv} and {fail_csv}")
    if fails:
        raise SystemExit(f"Task {args.task_id}: {len(fails)} runs failed; see {fail_csv}")


if __name__ == "__main__":
    main()

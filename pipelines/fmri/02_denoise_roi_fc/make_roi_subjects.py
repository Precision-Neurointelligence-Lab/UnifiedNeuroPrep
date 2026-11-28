#!/usr/bin/env python3
"""List fMRIPrep subjects whose ROI/FC outputs are incomplete (any run x atlas CSV missing), or whose runs have all
their CSVs but no "ok" row in any step-2 summary (<out-dir>/mean_fd_chunks/**/mean_fd_summary_job*.csv, the files that
make roi_run_summary.csv). The second case is a task stopped by its time limit before it wrote its summary (before
2026-11-14 the summary was written only at the end of a task); listing the subject again rebuilds the row (its CSVs
are skipped, so this is quick).

Cheap: only checks file names, nothing is loaded. With --all, every subject with preprocessed BOLD
is listed (the extraction still skips existing CSV pairs).
"""

import argparse
import csv
from pathlib import Path

import denoise_roi_fc as pipeline


def runs_with_summary_row(out_dir: Path) -> set:
    """bold file names with an ok row in any step-2 summary (same files as 03_mean_fd/merge_roi_fd_summaries.py)."""
    done = set()
    for f in (out_dir / "mean_fd_chunks").rglob("mean_fd_summary_job*.csv"):
        try:
            with f.open(newline="") as fh:
                for r in csv.DictReader(fh):
                    if r.get("status") == "ok":
                        done.add(r.get("bold_file") or Path(r.get("bold_path") or "").name)
        except (OSError, csv.Error, UnicodeDecodeError):
            continue
    return done


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fmriprep-dir", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--subject-list", type=Path, required=True, help="Output TXT, one sub-<label> per line.")
    p.add_argument("--atlases", nargs="+", default=None)
    p.add_argument("--all", action="store_true", help="List every subject with BOLD, done or not.")
    args = p.parse_args()

    atlases = args.atlases or list(pipeline.ATLAS_FILES)
    todo, n_with_bold, n_runs_missing, n_no_row = [], 0, 0, 0
    have_row = runs_with_summary_row(args.out_dir)
    for sub_dir in sorted(args.fmriprep_dir.glob("sub-*")):
        if not sub_dir.is_dir():
            continue
        bolds = pipeline.bold_files_for_subject(sub_dir)
        if not bolds:
            continue
        n_with_bold += 1
        missing = [b for b in bolds for a in atlases
                   if not all(f.exists() for f in pipeline.expected_outputs(b, a, args.out_dir))]
        n_runs_missing += len(missing)
        no_row = [b for b in bolds if b not in missing and b.name not in have_row]
        n_no_row += len(no_row)
        if args.all or missing or no_row:
            todo.append(sub_dir.name)

    args.subject_list.parent.mkdir(parents=True, exist_ok=True)
    args.subject_list.write_text("".join(f"{s}\n" for s in todo), encoding="utf-8")
    print(f"Subjects with preprocessed BOLD: {n_with_bold}")
    print(f"Missing run x atlas outputs: {n_runs_missing}")
    print(f"Runs with all outputs but no summary row (rebuilt by listing their subject): {n_no_row}")
    print(f"Subjects to process: {len(todo)} -> {args.subject_list}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Merge the per-task mean_fd_summary_job*.csv files written by 02_denoise_roi_fc into one CSV.

These rows also carry the run status (ok/failed), TR, n_volumes and confounds used, so the merged
table doubles as a processing log. For a run listed more than once the newest row (by file
modification time) is kept.
"""

import argparse
from pathlib import Path

import pandas as pd


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--summary-dir", type=Path, required=True, help="$ROI_DIR/mean_fd_chunks")
    p.add_argument("--out-csv", type=Path, required=True)
    args = p.parse_args()

    # Oldest first by modification time, so the newest row of a run wins. Sorting by path alone put the per-session
    # summaries of the in-task extraction (mean_fd_chunks/in_task/<tag>/) after every dated step-2 folder, so a stale
    # in-task row could hide a later recomputation (ExampleStudy 2026-10-28).
    files = sorted(args.summary_dir.rglob("mean_fd_summary_job*.csv"), key=lambda f: (f.stat().st_mtime, str(f)))
    dfs = [pd.read_csv(f).assign(summary_file=str(f)) for f in files if f.stat().st_size > 1]
    if not dfs:
        raise SystemExit(f"No mean_fd_summary_job*.csv files under {args.summary_dir}")
    merged = pd.concat(dfs, ignore_index=True)
    key = merged["bold_path"].fillna(merged["subject"])
    merged = merged.loc[~key.duplicated(keep="last")]
    args.out_csv.parent.mkdir(parents=True, exist_ok=True)
    merged.to_csv(args.out_csv, index=False)
    n_failed = int((merged["status"] != "ok").sum())
    print(f"Merged {len(files)} files -> {args.out_csv} ({len(merged)} runs, {n_failed} failed)")


if __name__ == "__main__":
    main()

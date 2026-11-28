#!/usr/bin/env python3
"""Copy selected BIDS session folders for QSIPrep problem cases.

This is intended for HPC use after generating a CSV like
`qsiprep_failed_sessions_summary.csv`. By default it copies only sessions
whose `primary_issue_type` is `raw_src_bval_bvec_not_found`.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path


DEFAULT_ISSUE_TYPE = "raw_src_bval_bvec_not_found"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Copy sub-*/ses-* folders for sessions listed in a QSIPrep "
            "failure summary CSV."
        )
    )
    parser.add_argument(
        "summary_path",
        type=Path,
        help="Path to a session summary file (.csv or .json)",
    )
    parser.add_argument(
        "bids_root",
        type=Path,
        help="Path to the source BIDS root on HPC",
    )
    parser.add_argument(
        "destination_root",
        type=Path,
        help="Path to the destination folder that will receive copied sessions",
    )
    parser.add_argument(
        "--issue-type",
        default=DEFAULT_ISSUE_TYPE,
        help=(
            "Only copy rows matching this primary_issue_type "
            f"(default: {DEFAULT_ISSUE_TYPE})"
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be copied without copying files",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace destination session folders if they already exist",
    )
    return parser.parse_args()


def _load_targets_from_csv(summary_path: Path, issue_type: str) -> set[tuple[str, str]]:
    targets: set[tuple[str, str]] = set()
    with summary_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        required = {"subject", "failing_session", "primary_issue_type"}
        missing = required.difference(reader.fieldnames or [])
        if missing:
            missing_str = ", ".join(sorted(missing))
            raise ValueError(f"CSV missing required columns: {missing_str}")

        for row in reader:
            if row["primary_issue_type"] != issue_type:
                continue
            subject = row["subject"].strip()
            session = row["failing_session"].strip()
            if subject and session:
                targets.add((subject, session))

    return targets


def _load_targets_from_json(summary_path: Path, issue_type: str) -> set[tuple[str, str]]:
    with summary_path.open(encoding="utf-8-sig") as f:
        data = json.load(f)

    if not isinstance(data, list):
        raise ValueError("JSON summary must be a list of objects")

    targets: set[tuple[str, str]] = set()
    for row in data:
        if not isinstance(row, dict):
            raise ValueError("JSON summary entries must be objects")
        if row.get("primary_issue_type") != issue_type:
            continue
        subject = str(row.get("subject", "")).strip()
        session = str(row.get("failing_session", "")).strip()
        if subject and session:
            targets.add((subject, session))

    return targets


def load_targets(summary_path: Path, issue_type: str) -> list[tuple[str, str]]:
    if not summary_path.is_file():
        raise FileNotFoundError(f"Summary file not found: {summary_path}")

    suffix = summary_path.suffix.lower()
    if suffix == ".csv":
        targets = _load_targets_from_csv(summary_path, issue_type)
    elif suffix == ".json":
        targets = _load_targets_from_json(summary_path, issue_type)
    else:
        raise ValueError(
            "Unsupported summary file format. Use .csv or .json."
        )

    return sorted(targets)


def copy_session(
    source_root: Path,
    destination_root: Path,
    subject: str,
    session: str,
    dry_run: bool,
    overwrite: bool,
) -> str:
    source = source_root / f"sub-{subject}" / f"ses-{session}"
    destination = destination_root / f"sub-{subject}" / f"ses-{session}"

    if not source.is_dir():
        return f"MISSING\t{subject}\t{session}\t{source}"

    if destination.exists():
        if not overwrite:
            return f"SKIP_EXISTS\t{subject}\t{session}\t{destination}"
        if not dry_run:
            shutil.rmtree(destination)

    if dry_run:
        return f"DRY_RUN\t{subject}\t{session}\t{source} -> {destination}"

    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination)
    return f"COPIED\t{subject}\t{session}\t{destination}"


def main() -> int:
    args = parse_args()
    targets = load_targets(args.summary_path, args.issue_type)

    if not targets:
        print(
            f"No sessions found in {args.summary_path} for "
            f"primary_issue_type={args.issue_type!r}",
            file=sys.stderr,
        )
        return 1

    copied = 0
    skipped = 0
    missing = 0

    for subject, session in targets:
        status = copy_session(
            source_root=args.bids_root,
            destination_root=args.destination_root,
            subject=subject,
            session=session,
            dry_run=args.dry_run,
            overwrite=args.overwrite,
        )
        print(status)
        if status.startswith(("COPIED", "DRY_RUN")):
            copied += 1
        elif status.startswith("SKIP_EXISTS"):
            skipped += 1
        elif status.startswith("MISSING"):
            missing += 1

    print(
        "\nSummary:"
        f" selected={len(targets)}"
        f" copied_or_listed={copied}"
        f" skipped_existing={skipped}"
        f" missing_source={missing}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

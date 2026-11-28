#!/usr/bin/env python3

"""Collect DWI JSON files for selected failed QSIPrep subjects.

This script is intended to run on HPC. It scans QSIPrep ``.out`` logs,
identifies subjects whose jobs failed because required DWI metadata could not
be patched, and copies all ``*_dwi.json`` files for those subjects into one
destination folder.

By default it copies all sessions for each failed subject, which matches the
current workflow need. A narrower ``failed-sessions`` mode is also available
when subject selection comes from QSIPrep logs.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path


FAILED_METADATA_MARKER = "Unable to patch all required DWI metadata fields:"
FAILED_JSON_RE = re.compile(
    r"(sub-[A-Za-z0-9]+/ses-[A-Za-z0-9]+/dwi/(sub-[A-Za-z0-9]+_ses-[A-Za-z0-9]+_dwi\.json))"
)
SUBJECT_FROM_LOG_RE = re.compile(r"^qsiprep_(.+)\.out$")


@dataclass(frozen=True)
class FailedLogInfo:
    subject: str
    failed_sessions: tuple[str, ...]
    log_path: Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Copy DWI JSON sidecars for subjects whose QSIPrep logs show "
            "missing TotalReadoutTime/EffectiveEchoSpacing metadata."
        )
    )
    parser.add_argument(
        "logs_dir",
        type=Path,
        nargs="?",
        help="Directory containing qsiprep_*.out logs.",
    )
    parser.add_argument(
        "bids_root",
        type=Path,
        help="Root of the BIDS dataset on HPC.",
    )
    parser.add_argument(
        "output_dir",
        type=Path,
        help="Destination directory where matching *_dwi.json files are copied.",
    )
    parser.add_argument(
        "--subjects-file",
        type=Path,
        help=(
            "Optional text file with one subject label per line, for example "
            "ExampleSubject or sub-ExampleSubject. When provided, subject selection "
            "comes from this file instead of scanning logs_dir."
        ),
    )
    parser.add_argument(
        "--copy-mode",
        choices=("all-subject-sessions", "failed-sessions"),
        default="all-subject-sessions",
        help=(
            "Copy all DWI JSONs for each failed subject, or only the sessions "
            "that were explicitly mentioned in the log. Default: all-subject-sessions"
        ),
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing files in the destination directory.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be copied without writing files.",
    )
    return parser.parse_args()


def discover_failed_logs(logs_dir: Path) -> list[FailedLogInfo]:
    failed: list[FailedLogInfo] = []
    for log_path in sorted(logs_dir.glob("qsiprep_*.out")):
        match = SUBJECT_FROM_LOG_RE.match(log_path.name)
        if not match:
            continue

        subject = match.group(1)
        text = log_path.read_text(encoding="utf-8", errors="replace")
        if FAILED_METADATA_MARKER not in text:
            continue

        sessions: list[str] = []
        for path_match, filename in FAILED_JSON_RE.findall(text):
            session_label = filename.split("_")[1]
            if session_label not in sessions:
                sessions.append(session_label)

        failed.append(
            FailedLogInfo(
                subject=subject,
                failed_sessions=tuple(sessions),
                log_path=log_path,
            )
        )
    return failed


def iter_subject_jsons(bids_root: Path, subject: str) -> list[Path]:
    subject_dir = bids_root / f"sub-{subject}"
    if not subject_dir.is_dir():
        return []
    return sorted(subject_dir.glob("ses-*/dwi/*_dwi.json"))


def filter_failed_session_jsons(paths: list[Path], failed_sessions: tuple[str, ...]) -> list[Path]:
    if not failed_sessions:
        return []
    wanted = set(failed_sessions)
    selected: list[Path] = []
    for path in paths:
        session = next((part for part in path.parts if part.startswith("ses-")), None)
        if session in wanted:
            selected.append(path)
    return selected


def load_subjects_file(subjects_file: Path) -> list[str]:
    subjects: list[str] = []
    for raw_line in subjects_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        subject = line[4:] if line.startswith("sub-") else line
        if subject not in subjects:
            subjects.append(subject)
    return subjects


def main() -> int:
    args = parse_args()
    logs_dir = args.logs_dir.resolve() if args.logs_dir else None
    bids_root = args.bids_root.resolve()
    output_dir = args.output_dir.resolve()
    subjects_file = args.subjects_file.resolve() if args.subjects_file else None

    if not bids_root.is_dir():
        print(f"BIDS root not found: {bids_root}", file=sys.stderr)
        return 1
    if subjects_file is None and logs_dir is None:
        print("Either logs_dir or --subjects-file is required.", file=sys.stderr)
        return 1
    if subjects_file is not None and not subjects_file.is_file():
        print(f"Subjects file not found: {subjects_file}", file=sys.stderr)
        return 1
    if subjects_file is None and logs_dir is not None and not logs_dir.is_dir():
        print(f"Logs dir not found: {logs_dir}", file=sys.stderr)
        return 1
    if subjects_file is not None and args.copy_mode == "failed-sessions":
        print(
            "--copy-mode failed-sessions requires logs_dir because failed session "
            "labels are parsed from qsiprep_*.out files.",
            file=sys.stderr,
        )
        return 1

    failed_logs: list[FailedLogInfo] = []
    if subjects_file is not None:
        selected_subjects = load_subjects_file(subjects_file)
        if not selected_subjects:
            print(f"No subjects found in subjects file: {subjects_file}")
            return 0
        failed_logs = [
            FailedLogInfo(subject=subject, failed_sessions=tuple(), log_path=subjects_file)
            for subject in selected_subjects
        ]
    else:
        assert logs_dir is not None
        failed_logs = discover_failed_logs(logs_dir)
        if not failed_logs:
            print("No QSIPrep logs with metadata patch failures were found.")
            return 0

    if not args.dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)

    seen_destinations: set[Path] = set()
    copied = 0
    skipped_existing = 0
    missing_subject_dirs: list[str] = []

    for item in failed_logs:
        subject_jsons = iter_subject_jsons(bids_root, item.subject)
        if not subject_jsons:
            missing_subject_dirs.append(item.subject)
            print(f"MISSING sub-{item.subject}: no ses-*/dwi/*_dwi.json under {bids_root}")
            continue

        if args.copy_mode == "failed-sessions":
            source_paths = filter_failed_session_jsons(subject_jsons, item.failed_sessions)
        else:
            source_paths = subject_jsons

        if not source_paths:
            print(
                f"SKIP sub-{item.subject}: no JSON files matched copy-mode={args.copy_mode} "
                f"(failed sessions: {', '.join(item.failed_sessions) or 'none parsed'})"
            )
            continue

        print(
            f"sub-{item.subject}: {len(source_paths)} file(s) "
            f"(failed sessions: {', '.join(item.failed_sessions) or 'none parsed'})"
        )

        for source_path in source_paths:
            destination = output_dir / source_path.name
            if destination in seen_destinations:
                print(f"SKIP duplicate destination name: {destination.name}")
                continue
            seen_destinations.add(destination)

            if destination.exists() and not args.overwrite:
                skipped_existing += 1
                print(f"SKIP existing {destination}")
                continue

            if args.dry_run:
                print(f"DRYRUN {source_path} -> {destination}")
            else:
                shutil.copy2(source_path, destination)
                print(f"COPY   {source_path} -> {destination}")
            copied += 1

    print("")
    print("Summary")
    print(f"  failed_logs: {len(failed_logs)}")
    print(f"  copied_or_would_copy: {copied}")
    print(f"  skipped_existing: {skipped_existing}")
    print(f"  missing_subject_dirs: {len(missing_subject_dirs)}")

    if missing_subject_dirs:
        print("")
        print("Subjects with no matching source JSONs")
        for subject in missing_subject_dirs:
            print(f"  sub-{subject}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

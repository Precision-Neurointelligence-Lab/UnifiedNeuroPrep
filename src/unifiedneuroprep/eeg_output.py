"""Select EEG recording outputs represented by the current run index."""
from __future__ import annotations

import csv
from pathlib import Path


def recording_sources(root: Path, *, strict: bool = False) -> list[Path]:
    index = root / "index.csv"
    if not index.is_file():
        return sorted(path for path in root.glob("sub-*") if path.is_dir())
    sources: list[Path] = []
    with index.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        required = {"subject", "session", "recording", "condition", "status"}
        if not reader.fieldnames or not required.issubset(reader.fieldnames):
            if strict:
                raise ValueError(f"EEG index is missing required columns: {index}")
            return sorted(path for path in root.glob("sub-*") if path.is_dir())
        for row in reader:
            if not row["condition"]:
                continue
            parts = [row[name] for name in ("subject", "recording", "condition")]
            if row["session"]:
                parts.append(row["session"])
            if any(not part or part in (".", "..") or "/" in part or "\\" in part for part in parts):
                raise ValueError(f"invalid EEG recording path in {index}")
            folder = root / row["subject"]
            if row["session"]:
                folder /= row["session"]
            folder = folder / row["recording"] / row["condition"]
            if strict and row["status"] == "success" and not (folder / "recording_summary.json").is_file():
                raise ValueError(f"successful EEG recording is missing its summary: {folder}")
            if folder.is_dir():
                sources.append(folder)
    return sorted(set(sources))

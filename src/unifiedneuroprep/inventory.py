from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
import re

from .project import Project
from .extensions import Extension, has_input

_EEG_EXT = (".edf", ".bdf", ".vhdr", ".set", ".fif", ".cnt", ".gdf", ".mff")
_NATURAL = re.compile(r"(\d+)")


def _sort_key(label: str) -> list[object]:
    return [int(x) if x.isdigit() else x.lower() for x in _NATURAL.split(label)]


@dataclass(frozen=True)
class Session:
    participant_id: str
    session_id: str
    smri: bool
    fmri: bool
    dwi: bool
    eeg: bool
    flair: bool
    visit_order: int = 0
    visit_count: int = 0

    @property
    def cross(self) -> bool:
        return self.visit_order == 1

    @property
    def long(self) -> bool:
        return self.visit_count > 1


def _has(folder: Path, suffix: str, extensions: tuple[str, ...] = (".nii", ".nii.gz")) -> bool:
    if not folder.is_dir():
        return False
    for file in folder.iterdir():
        if file.is_file() or (file.suffix == ".mff" and file.is_dir()):  # EGI .mff is a folder
            for extension in extensions:
                if file.name.endswith(extension) and file.name[:-len(extension)].endswith(suffix):
                    return True
    return False


def discover(bids: Path, extensions: dict[str, Extension] | None = None) -> list[Session]:
    rows: list[Session] = []
    for sub in sorted((p for p in bids.glob("sub-*") if p.is_dir()), key=lambda p: _sort_key(p.name)):
        visits = sorted((p for p in sub.glob("ses-*") if p.is_dir()), key=lambda p: _sort_key(p.name))
        if not visits:
            visits = [sub]
        found: list[Session] = []
        for visit in visits:
            anat, func, dwi, eeg = (visit / d for d in ("anat", "func", "dwi", "eeg"))
            t1 = _has(anat, "_T1w")
            flair = t1 and _has(anat, "_FLAIR")
            fmri = _has(func, "_bold")
            diffusion = _has(dwi, "_dwi")
            electro = _has(eeg, "_eeg", _EEG_EXT)
            extra = any(has_input(bids, sub.name, visit.name if visit != sub else "", ext)
                        for ext in (extensions or {}).values())
            if any((t1, flair, fmri, diffusion, electro, extra)):
                found.append(Session(sub.name, visit.name if visit != sub else "", t1, fmri, diffusion, electro, flair))
        for order, row in enumerate(found, 1):
            rows.append(Session(row.participant_id, row.session_id, row.smri, row.fmri,
                                row.dwi, row.eeg, row.flair, order, len(found)))
    return rows


def _normalize_id(value: str, prefix: str) -> str:
    return value if not value or value.startswith(prefix) else prefix + value


def read_phenotypes(project: Project) -> dict[tuple[str, str], dict[str, str]]:
    if not project.phenotype:
        return {}
    mapping = {k: project.phenotype_columns.get(k, k) for k in ("participant_id", "session_id", "sex", "diagnosis", "age")}
    result: dict[tuple[str, str], dict[str, str]] = {}
    with project.phenotype.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or mapping["participant_id"] not in reader.fieldnames:
            raise ValueError("phenotype table needs the mapped participant_id column")
        for row in reader:
            sub = _normalize_id((row.get(mapping["participant_id"]) or "").strip(), "sub-")
            ses = _normalize_id((row.get(mapping["session_id"]) or "").strip(), "ses-") if mapping["session_id"] in reader.fieldnames else ""
            if not sub:
                continue
            key = (sub, ses)
            if key in result:
                raise ValueError(f"duplicate phenotype key: {key}")
            result[key] = {k: (row.get(v) or "").strip() for k, v in mapping.items() if k in ("sex", "diagnosis", "age")}
    return result


def write_index(project: Project, rows: list[Session], destination: Path,
                extensions: dict[str, Extension] | None = None) -> None:
    phenotype = read_phenotypes(project)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=["participant_id", "session_id", "cross", "long",
                                                    "visit_order", "visit_count", "smri", "fmri", "dwi", "eeg", "flair",
                                                    *(extensions or {}).keys(), "sex", "diagnosis", "age"])
        writer.writeheader()
        for row in rows:
            fields = {name: getattr(row, name) for name in ("participant_id", "session_id", "cross", "long",
                        "visit_order", "visit_count", "smri", "fmri", "dwi", "eeg", "flair")}
            subject_values = phenotype.get((row.participant_id, ""), {})
            visit_values = phenotype.get((row.participant_id, row.session_id), {}) if row.session_id else {}
            for name in ("sex", "diagnosis"):
                fields[name] = visit_values.get(name) or subject_values.get(name, "")
            # A subject-level age is usually baseline age; do not repeat it for later visits.
            fields["age"] = (visit_values.get("age") or
                             (subject_values.get("age", "") if row.visit_order == 1 else ""))
            fields.update({name: has_input(project.bids, row.participant_id, row.session_id, ext)
                           for name, ext in (extensions or {}).items()})
            writer.writerow(fields)
    from .processing_log import log_inventory
    log_inventory(project, rows, destination)

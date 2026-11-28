#!/usr/bin/env python3
"""Build docs/LESSONS_INDEX.md: find the docs/LESSONS.md rows for one tool or topic without reading the whole file.

docs/LESSONS.md is the only source. The index lists, per tool/topic, the line numbers of the matching table rows,
and the line range of each section. An agent reads the index (a few
thousand tokens), then opens only the listed lines, e.g. `sed -n '57p' docs/LESSONS.md` or a file viewer with an
offset. Each skill folder carries its own sections as references/lessons.md with a matching
references/lessons-index.md (tools/build_skill_refs.py).

    python3 tools/build_lessons_index.py           # write docs/LESSONS_INDEX.md
    python3 tools/build_lessons_index.py --check   # exit 1 when the index is stale

Standard library only. Rebuild whenever docs/LESSONS.md changes (the test suite checks it).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "docs" / "LESSONS.md"
TARGET = REPO / "docs" / "LESSONS_INDEX.md"

# Topic -> regular expression matched on the whole row (case-sensitive unless (?i) is given).
TOPICS = [
    ("DICOM conversion (dcm2niix)", r"dcm2niix|DICOM|[Cc]onver(sion|ted|ting)\b"),
    ("BIDS layout, sidecars, inventory", r"\bBIDS\b|[Ss]idecar|participants\.tsv|sessions\.tsv|\bentit(y|ies)\b"),
    ("Image headers and orientation", r"qform|sform|[Hh]eader|orientation|scl_slope|voxel size|obliqu"),
    ("Field maps and distortion correction", r"(?i)field.?map|\bsdc\b|distortion|phase.encoding|intendedfor"
                                             r"|b0fieldidentifier|topup|syn-sdc"),
    ("fMRIPrep", r"fMRIPrep"),
    ("FreeSurfer (recon-all, aseg, surfaces)", r"FreeSurfer|recon-all|\baseg\b|aparc|eTIV|surfaces?\b"),
    ("FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA)", r"\bFSL\b|\bBET\b|\bFAST\b|\bFIRST\b|FLIRT|FNIRT|\beddy\b"
                                                           r"|BIANCA|MELODIC|\bFEAT\b"),
    ("Registration, templates, MNI space", r"MNI|[Rr]egistration|[Ww]arp|TemplateFlow|template|\bANTs\b|affine"),
    ("Slice timing, TR, BOLD metadata", r"[Ss]lice ?[Tt]iming|\bTR\b|RepetitionTime|dummy|non-steady"),
    ("Confounds, motion, denoising, scrubbing", r"[Cc]onfound|\bFD\b|[Mm]otion|[Dd]enois|[Ss]crub|band-pass"
                                                r"|global signal|\bGSR\b|aCompCor|CompCor"),
    ("Atlases, ROI time series, FC matrices", r"[Aa]tlas|[Pp]arcellation|Schaefer|\bROI\b|\bFC\b|[Cc]onnectivity"
                                              r"|time series"),
    ("QSIPrep / DWI preprocessing", r"QSIPrep|\bDWI\b|b-?vals?\b|b-?vecs?\b|\.bval|\.bvec|gradient|\bshells\b|-shell"),
    ("QSIRecon, tractography, structural connectomes", r"QSIRecon|MRtrix|DSI Studio|tractogra|streamlines?\b"
                                                       r"|connectome|\bFA\b|tensor|\bDTI\b"),
    ("EEG and MNE (ICA, ICLabel, montage, events)", r"\bEEG\b|\bMNE\b|ICLabel|\bICA\b|montage|[Ee]vent markers"
                                                    r"|PowerLineFrequency|[Ee]ye-state"),
    ("FLAIR and white-matter lesions (LST-AI, WMH)", r"FLAIR|\bWMH\b|LST-AI|[Ll]esion"),
    ("QC review, flags, exclusion", r"\bQC\b|[Qq]uality|\bflags?\b|[Ff]lagged|[Ee]xclu|verdict|[Oo]utlier"),
    ("Slurm, job arrays, time limits, reruns", r"Slurm|sbatch|squeue|scancel|\barrays?\b|[Pp]artition|[Pp]reempt"
                                               r"|[Tt]ime limit|requeue|[Rr]erun|[Rr]etry"),
    ("Containers and environments (Apptainer, Python)", r"[Aa]pptainer|Singularity|Docker|[Cc]ontainers?\b"
                                                        r"|\.sif\b|glibc|conda|\bpip\b|Python|[Ee]nvironment"),
    ("Disk space, work folders, cleanup", r"[Dd]isk|[Ss]cratch|[Qq]uota|work (folder|dir)|work_dir|[Cc]lean"
                                          r"|inodes?|\bspace\b"),
    ("Packaging, manifests, delivery", r"[Pp]ackag|[Mm]anifest|[Dd]eliver|[Aa]rchive|[Cc]hecksum|known.issues"),
    ("Phenotypes, ages, IDs, sessions", r"[Pp]henotype|\b[Aa]ges?\b|\b[Ss]ex\b|[Dd]iagnosis|subject ID|session label"),
    ("Data transfer (download, upload)", r"[Dd]ownload|[Uu]pload|rclone|[Tt]ransfer"),
]



def split_cells(line: str) -> list[str]:
    body = line.strip().strip("|")
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", body)]


def lesson_rows(text: str) -> list[tuple[int, str, str, str]]:
    """(line number, section, symptom, whole row) for every lesson row."""
    rows, section = [], ""
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if not line.startswith("| ") or not section:
            continue
        cells = split_cells(line)
        if len(cells) < 2 or set(cells[0]) <= {"-", " "} or cells[0] == "What can go wrong":
            continue
        rows.append((number, section, cells[0], line))
    return rows


def build(text: str) -> str:
    rows = lesson_rows(text)
    sections = list(dict.fromkeys(section for _, section, _, _ in rows))
    out = [
        "# Lessons index",
        "",
        "Generated from `docs/LESSONS.md` by `tools/build_lessons_index.py`; do not edit by hand. Use it to open only",
        "the lesson rows that matter for a task instead of reading the whole file: pick the topic, then read the",
        "listed line numbers of `docs/LESSONS.md` (for example `sed -n '57p;102p' docs/LESSONS.md`; each row is one line). Each",
        "skill folder carries its own sections as `references/lessons.md` with a matching `references/lessons-index.md`",
        "(written by `tools/build_skill_refs.py`). A row can appear under several topics. Topics are keyword matches, so",
        "also skim the section list below when a topic is missing.",
        "",
        f"{len(rows)} lesson rows.",
        "",
        "## By tool or topic",
        "",
        "| Topic | Rows | Lines in docs/LESSONS.md |",
        "| --- | --- | --- |",
    ]
    for topic, pattern in TOPICS:
        regex = re.compile(pattern)
        lines = [str(number) for number, _, _, row in rows if regex.search(row)]
        out.append(f"| {topic} | {len(lines)} | {' '.join(lines) or '-'} |")
    out += ["", "## By section", "", "| Section | Rows | Lines |", "| --- | --- | --- |"]
    for section in sections:
        lines = [number for number, sec, _, _ in rows if sec == section]
        out.append(f"| {section} | {len(lines)} | {lines[0]}-{lines[-1]} |")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when docs/LESSONS_INDEX.md is stale")
    args = parser.parse_args(argv)
    content = build(SOURCE.read_text(encoding="utf-8"))
    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
        if current != content:
            print(f"{TARGET.relative_to(REPO)} is stale; run python3 tools/build_lessons_index.py", file=sys.stderr)
            return 1
        print(f"{TARGET.relative_to(REPO)} is up to date")
        return 0
    TARGET.write_text(content, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

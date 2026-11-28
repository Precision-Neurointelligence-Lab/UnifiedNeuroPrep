#!/usr/bin/env python3
"""Build website/lessons-data.js from docs/LESSONS.md.

docs/LESSONS.md is the only source of the lesson text. This script splits each
table row into a symptom (first column), an optional explanation ("why", the
leading descriptive sentences of the second column) and the fix (the rest of
the second column), moves a trailing source note such as "(PL 17)" into its own
field, and adds two facets for the website filters: the modality routes and the
processing stage. Nothing is reworded; why + fix + note reproduce the second
column exactly.

    python3 tools/build_lessons_data.py           # write website/lessons-data.js
    python3 tools/build_lessons_data.py --check   # exit 1 when the file is stale

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "docs" / "LESSONS.md"
TARGET = REPO / "website" / "lessons-data.js"

MODALITIES = [
    ("general", "General (all routes)"),
    ("smri", "sMRI"),
    ("fmri", "Resting fMRI"),
    ("dwi", "DWI"),
    ("eeg", "EEG"),
    ("flair", "FLAIR / WMH"),
]
STAGES = [
    ("inventory", "Inventory"),
    ("preflight", "Pre-flight"),
    ("preprocessing", "Preprocessing"),
    ("qc", "QC and review"),
    ("packaging", "Packaging and delivery"),
    ("scheduler", "Scheduler and cluster"),
    ("transfer", "Transfer"),
]

# Section heading -> (section key, modality set by the section or None, default stage).
# A section without a modality takes its modalities from keywords; one that names
# several modalities lists the keyword groups it may use.
SECTIONS = {
    "Inputs and study design": ("inputs", None, "preflight"),
    "sMRI and FreeSurfer": ("smri", "smri", "preprocessing"),
    "Resting fMRI and functional connectivity": ("fmri", "fmri", "preprocessing"),
    "DWI and structural connectivity": ("dwi", "dwi", "preprocessing"),
    "EEG, FLAIR and review": ("eeg-flair", ("eeg", "flair"), "preprocessing"),
    "Scheduling, reruns and job scripts": ("scheduling", None, "scheduler"),
    "Review, packaging and delivery": ("review", None, "packaging"),
}

# Modality keywords, matched on the whole lesson (case-sensitive).
MODALITY_WORDS = {
    "smri": r"\bT1w\b|FreeSurfer|recon-all|\baseg\b|MP2RAGE|\bsMRI|cortical",
    "fmri": r"\bBOLD\b|\bfMRI\b|fMRIPrep|confounds?\b|\bFC\b|[Ss]lice ?[Tt]iming|band-pass|\bTR\b|resting",
    "dwi": r"\bDWI\b|diffusion|QSIPrep|QSIRecon|\bb-?vals?\b|\bb-?vecs?\b|\.bval|\.bvec|tractogram|streamlines?\b|MRtrix|DSI Studio",
    "eeg": r"\bEEG\b|\bICA\b|ICLabel|montage|[Ee]ye-state|\bMNE\b|notch|PowerLineFrequency|onnxruntime|\bchannels?\b"
            r"|[Ee]vent markers|[Cc]ondition|\brecording|adapter",
    "flair": r"FLAIR|\bWMH\b|LST-AI|\blesion|BIANCA",
}

# Stage rules, matched on the symptom (first column, case-insensitive); the first
# match wins, otherwise the section default applies. A rule with a section tuple
# applies only in those sections.
STAGE_RULES = [
    ("transfer", r"download|upload|transfer|\brclone\b|oauth|\btokens?\b|remote|delivering share|streaming", None),
    ("scheduler", r"slurm|sbatch|squeue|scontrol|scancel|\bqueue|\bjobs?\b|\barrays?\b|partition|preempt|requeue"
                  r"|time limit|time out|timeout|\bthreads?\b|\bcpus\b|\bmachines?\b|\bworkers?\b|submi(t|ssion)"
                  r"|\bscripts?\b|set -u|pipefail|interpreter|environment|containers?\b|glibc|\btasks\b|\bchains\b"
                  r"|half-written|cut short by a kill", None),
    ("qc", r"\bqc\b|quality|\bflags?\b|flagged|\bdice\b|motion|outliers?|thresholds?|verdict|fail rule", None),
    ("packaging", r"packag|deliver|archive|\bindex\b|manifest|known.issues|aggregat|summary|collector|\btables?\b"
                  r"|staging", None),
    ("preflight", r"intendedfor|field.map", ("inputs", "dwi")),
    ("preflight", r"pre-?flight|sidecar|\bjson\b|header|\bqform\b|\bsform\b|\btr\b|slices?\b"
                  r"|\.bvals?\b|\.bvecs?\b|gradients?|truncated|0 bytes|metadata|voxel values|readout"
                  r"|phase.encoding|b0fieldidentifier|powerlinefrequency|obliquity|spline grids|re-centred"
                  r"|uncompressed|named t1w", ("inputs", "fmri", "dwi", "eeg-flair")),
    ("inventory", r"inventory|phenotype|participant|\bage\b|\bsex\b|diagnosis|session labels?|\bids?\b"
                  r"|visit tags|conversion puts|copy of an earlier|several structural scans|acquisition time|date",
     None),
]

# Rows the keyword rules place in a less useful stage. The key is the start of
# the symptom text; every key must match exactly one lesson (checked on build).
STAGE_OVERRIDES = {
    "A short run from an unselected task blocks": "preflight",
    "A restart leaves empty surface files": "preprocessing",
    "A failed or suspicious visit gets a list of options": "qc",
    "A problem found after processing (corrupt volumes": "qc",
    "Reusable results are lost when a failed attempt is cleaned": "scheduler",
    "A rerun resumes when it should start over": "scheduler",
    "A failure is excluded although the data are fine": "qc",
    "Inputs or metadata change after a run starts": "preflight",
    "Every run is merged or thresholded during preprocessing": "preprocessing",
    "A BOLD run with one slice": "preflight",
    "QC time per visit grows with run length": "scheduler",
    "fMRIPrep 25.1.3 stops in report assembly": "preprocessing",
    "A visit is marked done although one run has no confounds": "preprocessing",
    "A packaging check requires motion values": "packaging",
    "A run's BOLD reference is a uniform disc": "qc",
    "DSI Studio's connectivity threshold is fixed": "preprocessing",
    "Two copies of streamlines (work and derivatives) fill scratch": "scheduler",
    "A comparison guard has no way past intended removals": "packaging",
    "Results appear in the delivery only after terabytes": "transfer",
    "A step changes a package's known issues": "packaging",
    "Replacing a visit that was delivered as \"failed\"": "packaging",
    "A low-contrast or noisy T1w produces plausible-looking tables": "qc",
    "Phenotype columns live in different files per site": "inventory",
    "A field map was applied in the wrong place": "qc",
}

SOURCE_NOTE = re.compile(r"\s*\(((?:PL|DWI|EEG|FLAIR)\b[^()]*)\)\s*$")
# Sentence openings that start an action (imperative verbs and conditional lead-ins).
ACTION_WORDS = set("""
Accept Add Address After Allow Apply Before Build Cap Check Choose Classify Compare Copy Count Create Cut
Decide Detect Do Drop Exclude Follow For Freeze Give Grep If Include Inspect Invalidate Judge Keep Let
Limit List Locate Look Make Mark Match Measure Move Never Normalise Once Pair Pass Preserve Print Probe
Process Provide Put Read Recheck Recompute Reconcile Record Recount Recreate Refresh Register Release
Remove Report Require Resend Resolve Resume Retain Retry Review Run Save Set Size Start Stop Store
Submit Summarize Take Test Treat Unless Unset Upload Use Validate Verify When Write
""".split())
ABBREVIATIONS = ("e.g.", "i.e.", "vs.", "etc.", "cf.", "approx.")


def split_row(line: str) -> list[str]:
    """Split a markdown table row on unescaped pipes; unescape \\| in cells."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells = re.split(r"(?<!\\)\|", body)
    return [cell.strip().replace("\\|", "|") for cell in cells]


def sentences(text: str) -> list[str]:
    """Split prose into sentences, never inside code spans, parentheses or quotes."""
    out, start, depth, code, quote = [], 0, 0, False, False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "`":
            code = not code
        elif not code:
            if ch == "(":
                depth += 1
            elif ch == ")" and depth:
                depth -= 1
            elif ch == '"':
                quote = not quote
            elif (ch in ".!?" and depth == 0 and not quote and i + 2 < len(text) and text[i + 1] == " "
                  and re.match(r"[A-Z0-9`\"(]", text[i + 2])
                  and not any(text[:i + 1].endswith(abbr) for abbr in ABBREVIATIONS)):
                out.append(text[start:i + 1])
                start = i + 2
                i += 1
        i += 1
    if start < len(text):
        out.append(text[start:])
    return out


def is_action(sentence: str) -> bool:
    """True when the sentence, or a clause after a colon or semicolon in it, starts with an action word."""
    first = re.match(r"[A-Za-z]+", sentence)
    if first and first.group(0) in ACTION_WORDS:
        return True
    return any(word.capitalize() in ACTION_WORDS for word in re.findall(r"[:;] ([a-z]+)", sentence))


def split_fix(text: str) -> tuple[str, str]:
    """Return (why, fix): leading descriptive sentences, then the action from the first imperative on."""
    parts = sentences(text)
    for index, sentence in enumerate(parts):
        if is_action(sentence):
            if index == 0:
                return "", text
            return " ".join(parts[:index]), " ".join(parts[index:])
    return "", text


def modalities_of(section: tuple, text: str) -> list[str]:
    fixed = section[1]
    if isinstance(fixed, str):
        return [fixed]
    allowed = fixed or tuple(MODALITY_WORDS)
    found = [key for key, _ in MODALITIES if key in allowed and re.search(MODALITY_WORDS[key], text)]
    return found or ["general"]


def stage_of(section: tuple, symptom: str) -> str:
    for prefix, stage in STAGE_OVERRIDES.items():
        if symptom.startswith(prefix):
            return stage
    for stage, pattern, only in STAGE_RULES:
        if only and section[0] not in only:
            continue
        if re.search(pattern, symptom, re.IGNORECASE):
            return stage
    return section[2]


def parse(markdown: str) -> list[dict]:
    lessons, section = [], None
    for line in markdown.splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            if title not in SECTIONS:
                raise ValueError(f"unknown LESSONS.md section {title!r}: add it to SECTIONS in {Path(__file__).name}")
            section = (title,) + SECTIONS[title]
            continue
        if not line.startswith("|") or section is None:
            continue
        cells = split_row(line)
        if len(cells) != 2:
            raise ValueError(f"expected 2 table cells, found {len(cells)}: {line[:80]}")
        if set(cells[0]) <= set("-: ") or cells[0] == "What can go wrong":
            continue
        symptom, action = cells
        note = SOURCE_NOTE.search(action)
        ref = note.group(1) if note else ""
        body = action[:note.start()] if note else action
        why, fix = split_fix(body)
        meta = section[1:]
        lessons.append({
            "n": len(lessons) + 1,
            "id": hashlib.sha1(symptom.encode("utf-8")).hexdigest()[:8],
            "section": section[0],
            "modalities": modalities_of(meta, symptom + " " + body),
            "stage": stage_of(meta, symptom),
            "symptom": symptom,
            "why": why,
            "fix": fix,
            "ref": ref,
        })
    ids = [lesson["id"] for lesson in lessons]
    if len(set(ids)) != len(ids):
        raise ValueError("two lessons share the same symptom text")
    return lessons


def check_overrides(lessons: list[dict]) -> None:
    """Every stage override must still match exactly one lesson (catches edited or removed rows)."""
    for prefix in STAGE_OVERRIDES:
        hits = sum(lesson["symptom"].startswith(prefix) for lesson in lessons)
        if hits != 1:
            raise ValueError(f"stage override {prefix!r} matches {hits} lessons: update STAGE_OVERRIDES")


def render(markdown: str) -> str:
    lessons = parse(markdown)
    check_overrides(lessons)
    head = {
        "source": "docs/LESSONS.md",
        "sections": [title for title in SECTIONS if any(lesson["section"] == title for lesson in lessons)],
        "modalities": [list(pair) for pair in MODALITIES],
        "stages": [list(pair) for pair in STAGES],
    }
    dump = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    lines = [
        "// Generated by tools/build_lessons_data.py from docs/LESSONS.md. Do not edit by hand;",
        "// edit docs/LESSONS.md and run: python3 tools/build_lessons_data.py",
        "window.UNP_LESSONS = " + dump(head)[:-1] + ',"lessons":[',
    ]
    lines += [dump(lesson) + ("," if index < len(lessons) - 1 else "") for index, lesson in enumerate(lessons)]
    lines.append("]};")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when website/lessons-data.js is out of date")
    args = parser.parse_args(argv)
    expected = render(SOURCE.read_text(encoding="utf-8"))
    current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
    if args.check:
        if current != expected:
            print(f"{TARGET.relative_to(REPO)} is out of date; run: python3 tools/build_lessons_data.py", file=sys.stderr)
            return 1
        print(f"{TARGET.relative_to(REPO)} is up to date")
        return 0
    if current != expected:
        TARGET.write_text(expected, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(REPO)} ({expected.count(chr(10)) - 4} lessons)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

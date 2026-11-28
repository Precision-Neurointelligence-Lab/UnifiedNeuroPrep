#!/usr/bin/env python3
"""Build the generated files that make each agent skill folder self-contained.

docs/LESSONS.md is the only source of the lessons. For every folder in skills/ that holds a SKILL.md this writes
- references/lessons.md: the sections of docs/LESSONS.md that matter for the skill (SKILL_SECTIONS below), copied
  row by row, so a skill copied alone (one folder from GitHub into ~/.claude/skills/ or ~/.agents/skills/) still
  carries the problems met before;
- references/lessons-index.md: per tool/topic the line numbers of those rows in references/lessons.md (same topics
  as tools/build_lessons_index.py), so an agent opens only the rows it needs.
It also writes .claude-plugin/marketplace.json (Claude Code plugin marketplace): one plugin per skill folder plus
one plugin with all skills, so users can run `/plugin marketplace add <owner>/<repo>` and `/plugin install`.

A skill folder that already holds a hand-written references/lessons.md (no generated header) has it renamed to
references/operational-notes.md first; if that name is taken too, the script stops and changes nothing.

    python3 tools/build_skill_refs.py           # write the files
    python3 tools/build_skill_refs.py --check   # exit 1 when a generated file is missing or stale

Standard library only. Re-run whenever docs/LESSONS.md, a SKILL.md description or the set of skill folders
changes (the test suite checks it). A new skill folder needs an entry in SKILL_SECTIONS; until then it gets every
section and a warning.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_lessons_index as lessons_index  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "docs" / "LESSONS.md"
SKILLS = REPO / "skills"
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"

MARKER = "Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit"
LESSONS_REL = "references/lessons.md"
INDEX_REL = "references/lessons-index.md"
RENAMED_REL = "references/operational-notes.md"

# Sections of docs/LESSONS.md, by the start of their "## " title. A key that matches no section is an error, so a
# renamed section cannot silently drop out of the skills.
SECTIONS = {
    "inputs": "Inputs and study design",
    "smri": "sMRI and FreeSurfer",
    "fmri": "Resting fMRI and functional connectivity",
    "dwi": "DWI and structural connectivity",
    "eeg_flair": "EEG, FLAIR and review",
    "scheduling": "Scheduling, reruns and job scripts",
    "review": "Review, packaging and delivery",
}
ALL = tuple(SECTIONS)

# Skill folder -> sections, in the order written. data-transfer: the transfer rows sit in Inputs (truncated source
# files, gzip -t after download), Scheduling (resumable copies, rate limits, token refresh, slow machines, purge of
# old modification times) and Review/delivery (checksum not size, two-phase uploads, stale remote items).
SKILL_SECTIONS = {
    "mri-preprocessing": ("inputs", "smri", "fmri", "scheduling"),
    "dwi-preprocessing": ("inputs", "dwi", "scheduling"),
    "eeg-preprocessing": ("inputs", "eeg_flair", "scheduling"),
    "flair-wmh": ("inputs", "eeg_flair", "scheduling"),
    "qc-review": ALL,
    "mri-data-organization": ("inputs", "review"),
    "data-transfer": ("inputs", "scheduling", "review"),
    # single-tool skills: the sections of the modalities the tool serves
    "using-neuro-skills": ("inputs",),
    "dcm2niix-bids": ("inputs",),
    "freesurfer-tool": ("inputs", "smri", "scheduling"),
    "fmriprep-tool": ("inputs", "smri", "fmri", "scheduling"),
    "nilearn-tool": ("inputs", "fmri"),
    "afni-spm-conn": ("inputs", "smri", "fmri"),
    "fsl-tool": ("inputs", "smri", "fmri", "dwi"),
    "hcp-pipelines": ("inputs", "smri", "fmri", "dwi"),
    "qsiprep-tool": ("inputs", "dwi", "scheduling"),
    "mrtrix3-tool": ("inputs", "dwi"),
    "dsi-studio-tool": ("inputs", "dwi"),
    "dipy-tool": ("inputs", "dwi"),
    "mne-eeg-tool": ("inputs", "eeg_flair"),
    "wmh-segmentation": ("inputs", "eeg_flair"),
}

MARKETPLACE_NAME = "unifiedneuroprep"
BUNDLE_NAME = "unifiedneuroprep-skills"
REPO_URL = "https://github.com/Precision-Neurointelligence-Lab/UnifiedNeuroPrep"


# ---------------------------------------------------------------- lessons

def split_sections(text: str) -> dict[str, list[str]]:
    """'## ' title -> its lines up to the last table row (heading, intro text and table; trailing text dropped)."""
    sections: dict[str, list[str]] = {}
    title = None
    for line in text.splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            sections[title] = [line]
        elif title is not None:
            sections[title].append(line)
    for title, lines in sections.items():
        last = max((i for i, line in enumerate(lines) if line.startswith("| ")), default=0)
        sections[title] = lines[:last + 1]
    return sections


def resolve_sections(text: str) -> dict[str, list[str]]:
    """Section key -> lines, failing loudly when a mapped title is not found."""
    found = split_sections(text)
    out = {}
    for key, prefix in SECTIONS.items():
        titles = [title for title in found if title.startswith(prefix)]
        if len(titles) != 1:
            raise SystemExit(f"docs/LESSONS.md: expected one section starting with {prefix!r}, found {titles}; "
                             f"update SECTIONS in tools/build_skill_refs.py")
        out[key] = found[titles[0]]
    return out


def sections_for(skill: str) -> tuple[str, ...]:
    return SKILL_SECTIONS.get(skill, ALL)


def build_lessons(skill: str, sections: dict[str, list[str]]) -> str:
    keys = sections_for(skill)
    titles = ", ".join(f'"{sections[key][0][3:].strip()}"' for key in keys)
    out = [
        f"# Lessons for {skill}",
        "",
        MARKER + ".",
        "",
        f"Reusable checks collected while preprocessing many studies; no source dataset is identified. This file holds "
        f"the sections {titles} of the shared lessons of UnifiedNeuroPrep. Each row is one line: "
        f"`{INDEX_REL}` lists the rows per tool and topic by line number in this file, so open only those lines "
        f"(for example `sed -n '12p;40p' {LESSONS_REL}` from the skill folder). The checks apply with the plain tools; "
        "a row describes what went wrong and what to check or do. A note such as \"(PL 33)\" names the numbered "
        "lesson of the source pipeline the row came from. Mentions of `./run.sh`, `docs/`, `pipelines/` or `src/` "
        "refer to the optional UnifiedNeuroPrep repository, where its CLI automates the check.",
    ]
    for key in keys:
        out += [""] + sections[key]
    return "\n".join(out).rstrip() + "\n"


def build_index(skill: str, lessons_text: str) -> str:
    rows = lessons_index.lesson_rows(lessons_text)
    out = [
        f"# Lessons index for {skill}",
        "",
        MARKER + ".",
        "",
        f"Use it to open only the lesson rows that matter for a task instead of reading all of `{LESSONS_REL}`: pick "
        f"the topic, then read the listed line numbers of `{LESSONS_REL}` (for example "
        f"`sed -n '12p;40p' {LESSONS_REL}` from the skill folder; each row is one line). A row can appear under "
        "several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.",
        "",
        f"{len(rows)} lesson rows.",
        "",
        "## By tool or topic",
        "",
        f"| Topic | Rows | Lines in {LESSONS_REL} |",
        "| --- | --- | --- |",
    ]
    for topic, pattern in lessons_index.TOPICS:
        regex = re.compile(pattern)
        lines = [str(number) for number, _, _, row in rows if regex.search(row)]
        if lines:
            out.append(f"| {topic} | {len(lines)} | {' '.join(lines)} |")
    out += ["", "## By section", "", "| Section | Rows | Lines |", "| --- | --- | --- |"]
    for section in dict.fromkeys(section for _, section, _, _ in rows):
        lines = [number for number, sec, _, _ in rows if sec == section]
        out.append(f"| {section} | {len(lines)} | {lines[0]}-{lines[-1]} |")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- marketplace

def front_matter(path: Path) -> dict[str, str]:
    """Top-level `key: value` pairs of a SKILL.md front matter (quotes removed); {} when there is none."""
    lines = path.read_text(encoding="utf-8").splitlines()
    fields: dict[str, str] = {}
    if not lines or lines[0].strip() != "---":
        return fields
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if not line.strip() or line.startswith((" ", "\t", "#")):
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        fields[key.strip()] = value
    return fields


def short(description: str, limit: int = 300) -> str:
    first = description.split(". ")[0].rstrip(".") + "."
    return first if len(first) <= limit else first[: limit - 3].rstrip() + "..."


def build_marketplace(skills: list[Path]) -> str:
    plugins = [{
        "name": BUNDLE_NAME,
        "source": "./skills",
        "description": "All UnifiedNeuroPrep agent skills (" + ", ".join(p.name for p in skills) + "). Install "
                       "either this bundle or single skills, not both.",
        "skills": ["./"],
        "category": "science",
        "keywords": ["neuroimaging", "bids", "mri", "eeg", "preprocessing"],
        "homepage": REPO_URL,
        "license": "MIT",
    }]
    for folder in skills:
        plugins.append({
            "name": folder.name,
            "source": f"./skills/{folder.name}",
            "description": short(front_matter(folder / "SKILL.md").get("description", folder.name)),
            "category": "science",
            "homepage": REPO_URL,
            "license": "MIT",
        })
    data = {
        "name": MARKETPLACE_NAME,
        "description": "Agent skills for multimodal neuroimaging preprocessing (sMRI, fMRI, DWI, FLAIR, EEG), QC "
                       "review, data organization and data transfer. Each skill folder is self-contained.",
        "owner": {"name": "UnifiedNeuroPrep contributors", "url": REPO_URL},
        "plugins": plugins,
    }
    return json.dumps(data, indent=2) + "\n"


# ---------------------------------------------------------------- driver

def skill_folders(root: Path = SKILLS) -> list[Path]:
    return sorted(p for p in root.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())


def is_generated(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open(encoding="utf-8") as fh:
        head = [next(fh, "") for _ in range(5)]
    return any(MARKER in line for line in head)


def planned_files(root: Path = SKILLS, source: Path = SOURCE) -> dict[Path, str]:
    """Every generated file -> its content."""
    sections = resolve_sections(source.read_text(encoding="utf-8"))
    skills = skill_folders(root)
    files: dict[Path, str] = {}
    for folder in skills:
        lessons = build_lessons(folder.name, sections)
        files[folder / LESSONS_REL] = lessons
        files[folder / INDEX_REL] = build_index(folder.name, lessons)
    files[root.parent / ".claude-plugin" / "marketplace.json"] = build_marketplace(skills)
    return files


def hand_written(root: Path = SKILLS) -> list[Path]:
    """Hand-written references/lessons.md files that must be renamed before writing."""
    return [folder / LESSONS_REL for folder in skill_folders(root)
            if (folder / LESSONS_REL).is_file() and not is_generated(folder / LESSONS_REL)]


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when a generated file is missing or stale")
    args = parser.parse_args(argv)
    unmapped = [p.name for p in skill_folders() if p.name not in SKILL_SECTIONS]
    for name in unmapped:
        print(f"warning: skills/{name} has no entry in SKILL_SECTIONS; it gets every section", file=sys.stderr)
    manual = hand_written()
    files = planned_files()
    if args.check:
        stale = [path for path, text in files.items()
                 if not path.is_file() or path.read_text(encoding="utf-8") != text]
        for path in manual:
            print(f"{path.relative_to(REPO)} is hand-written; it must be renamed to {RENAMED_REL}", file=sys.stderr)
        for path in stale:
            print(f"{path.relative_to(REPO)} is missing or stale", file=sys.stderr)
        if manual or stale:
            print("run: python3 tools/build_skill_refs.py", file=sys.stderr)
            return 1
        print(f"{len(files)} generated skill files are up to date")
        return 0
    blocked = [path for path in manual if (path.parent.parent / RENAMED_REL).exists()]
    if blocked:
        for path in blocked:
            print(f"{path.relative_to(REPO)} is hand-written and {RENAMED_REL} exists too; merge them by hand",
                  file=sys.stderr)
        return 1
    for path in manual:
        target = path.parent.parent / RENAMED_REL
        path.replace(target)
        print(f"renamed {path.relative_to(REPO)} -> {target.relative_to(REPO)} (update links to it)")
    changed = 0
    for path, text in files.items():
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        write_atomic(path, text)
        changed += 1
        print(f"wrote {path.relative_to(REPO)}")
    print(f"{len(files)} generated skill files, {changed} changed, {len(skill_folders())} skills")
    return 0


if __name__ == "__main__":
    sys.exit(main())

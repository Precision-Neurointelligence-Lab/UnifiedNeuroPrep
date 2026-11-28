"""Install the repository's coding-agent skills for Claude Code, Codex and Cursor.

./run.sh skills list
./run.sh skills install --target claude|codex|cursor|all [--scope user|project] [--project-dir DIR]
                        [--link] [--dry-run] [--force]
./run.sh skills check   [--target ...] [--scope user|project] [--project-dir DIR]

Where each agent reads skills (Agent Skills format: one folder per skill with SKILL.md whose YAML front matter
holds `name` and `description`):
- Claude Code: ~/.claude/skills/<name>/ (user) or <project>/.claude/skills/<name>/ (project).
- Codex: ~/.agents/skills/<name>/ (user) or <project>/.agents/skills/<name>/ (project); project scope also adds a
  marked block to <project>/AGENTS.md that points to the skills (read by Codex and other agents).
- Cursor: ~/.cursor/skills/<name>/ (user; no rules, Cursor rules are per project) or <project>/.cursor/skills/<name>/
  plus one rule per skill in <project>/.cursor/rules/unifiedneuroprep-<name>.mdc that points to the skill (project).
  Cursor also reads .agents/skills/ and, for compatibility, .claude/skills/ and .codex/skills/ (same scope), so a
  skill installed for Codex or Claude Code is visible to Cursor too: install and check note such duplicates, and at
  user scope no Cursor copy is written when ~/.agents/skills/<name> already holds an identical one.

Copied skills carry .unifiedneuroprep-skill.json (version + content hash). An existing file or folder that differs
is replaced only with --force, unless it is an earlier copy written by this installer and not edited since.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from . import __version__

MANIFEST = ".unifiedneuroprep-skill.json"
TARGETS = ("claude", "codex", "cursor")
AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex", "cursor": "Cursor"}
# Skill folders each agent reads, relative to the home folder (user) or the project (project). The first entry is
# where this installer writes. Cursor's Agent Skills page (https://cursor.com/docs/skills) lists .cursor/skills and
# .agents/skills, and reads .claude/skills and .codex/skills for compatibility, at both scopes.
AGENT_DIRS = {"claude": (".claude/skills",), "codex": (".agents/skills",),
              "cursor": (".cursor/skills", ".agents/skills")}
COMPAT_DIRS = {"cursor": (".claude/skills", ".codex/skills")}
START, END = "<!-- unifiedneuroprep:start -->", "<!-- unifiedneuroprep:end -->"
RULE_TAG = "<!-- unifiedneuroprep-skill"
_IGNORED_DIRS = {"__pycache__", ".git"}
_IGNORED_FILES = {MANIFEST, ".DS_Store"}
_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class SkillError(ValueError):
    pass


# ---------------------------------------------------------------- skills in the repository

def _repo() -> Path:
    return Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()


def default_source() -> Path:
    return _repo() / "skills"


def parse_frontmatter(text: str) -> dict[str, str]:
    """Top-level `key: value` pairs of the YAML front matter (the subset SKILL.md uses)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillError("SKILL.md must start with a '---' front matter line")
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        if not line.strip() or line.startswith((" ", "\t", "#")):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise SkillError(f"front matter line is not 'key: value': {line[:60]}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        fields[key.strip()] = value
    raise SkillError("SKILL.md front matter has no closing '---' line")


def validate_skill(folder: Path) -> list[str]:
    """Problems with a skill folder against the Agent Skills rules shared by Claude Code, Codex and Cursor."""
    path = folder / "SKILL.md"
    if not path.is_file():
        return ["no SKILL.md"]
    text = path.read_text(encoding="utf-8")
    try:
        fields = parse_frontmatter(text)
    except SkillError as exc:
        return [str(exc)]
    problems = []
    name, description = fields.get("name", ""), fields.get("description", "")
    if not _NAME.match(name) or len(name) > 64:
        problems.append(f"name {name!r}: 1-64 lowercase letters, digits and single hyphens")
    if name != folder.name:
        problems.append(f"name {name!r} does not match the folder name {folder.name!r}")
    if not 1 <= len(description) <= 1024:
        problems.append(f"description must have 1-1024 characters (has {len(description)})")
    for line in text.splitlines()[1:]:
        if line.strip() == "---":
            break
        raw = line.partition(":")[2].strip()
        if raw and raw[0] not in "'\"" and validate_value(raw):
            problems.append(f"front matter value of {line.partition(':')[0]!r} must be quoted for YAML")
    return problems


def skill_files(folder: Path) -> list[Path]:
    files = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if any(part in _IGNORED_DIRS for part in rel.parts) or path.name in _IGNORED_FILES:
            continue
        if path.suffix == ".pyc" or not path.is_file():
            continue
        files.append(path)
    return files


# Repository files every installed copy carries, so a skill installed outside the repository still has
# the shared lessons (all modalities). Path inside the skill -> path relative to the repository.
BUNDLED = {"references/repo-lessons.md": "docs/LESSONS.md",
           "references/repo-lessons-index.md": "docs/LESSONS_INDEX.md"}


def bundled_extras(source: Path) -> list[tuple[str, Path]]:
    """Bundled repository files that exist next to this skills folder (none for other sources)."""
    repo = source.parent
    return [(rel, repo / origin) for rel, origin in BUNDLED.items() if (repo / origin).is_file()]


def skill_entries(folder: Path, extras=()) -> list[tuple[str, Path]]:
    """(path inside the skill, file to copy), sorted; extras never replace a file of the skill itself."""
    entries = {path.relative_to(folder).as_posix(): path for path in skill_files(folder)}
    for rel, path in extras:
        entries.setdefault(rel, path)
    return sorted(entries.items())


def skill_hash(folder: Path, extras=()) -> str:
    digest = hashlib.sha256()
    for rel, path in skill_entries(folder, extras):
        digest.update(rel.encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode() + b"\n")
    return digest.hexdigest()


def discover(source: Path) -> list[dict]:
    if not source.is_dir():
        raise SkillError(f"skills folder not found: {source}")
    skills = []
    extras = bundled_extras(source)
    for folder in sorted(p for p in source.iterdir() if (p / "SKILL.md").is_file()):
        problems = validate_skill(folder)
        try:
            fields = parse_frontmatter((folder / "SKILL.md").read_text(encoding="utf-8"))
        except SkillError:
            fields = {}
        skills.append({"name": folder.name, "path": folder, "description": fields.get("description", ""),
                       "hash": skill_hash(folder, extras), "files": len(skill_entries(folder, extras)),
                       "extras": extras, "problems": problems})
    if not skills:
        raise SkillError(f"no skill folders with SKILL.md in {source}")
    return skills


def _summary(description: str, limit: int = 110) -> str:
    first = description.split(". ")[0].rstrip(".")
    return first if len(first) <= limit else first[: limit - 3].rstrip() + "..."


# ---------------------------------------------------------------- destinations

def destinations(target: str, scope: str, home: Path, project: Path | None) -> dict:
    """Folders and extra files one target uses in one scope."""
    base = home if scope == "user" else project
    sub = AGENT_DIRS[target][0]
    out = {"skills_dir": base / sub, "agents_md": None, "rules_dir": None}
    if target == "codex" and scope == "project":
        out["agents_md"] = base / "AGENTS.md"
    if target == "cursor" and scope == "project":  # Cursor rules exist only per project
        out["rules_dir"] = base / ".cursor" / "rules"
    return out


def other_reads(skills_dir: Path, base: Path) -> list[tuple[str, Path]]:
    """(agent, folder) pairs: other skill folders read by an agent that also reads skills_dir."""
    sub = skills_dir.relative_to(base).as_posix()
    reads = {agent: subs + COMPAT_DIRS.get(agent, ()) for agent, subs in AGENT_DIRS.items()}
    return [(agent, base / other) for agent, subs in reads.items() if sub in subs
            for other in subs if other != sub]


def _native(agent: str, folder: Path) -> bool:
    """True for a skill folder the agent reads natively (not only for compatibility)."""
    return any(folder.as_posix().endswith("/" + sub) for sub in AGENT_DIRS[agent])


def _identical(folder: Path, skill: dict, planned: set) -> bool:
    """True when folder holds (or this run will write) the same content as the skill."""
    return folder in planned or folder_state(folder, skill) in ("current", "linked", "unmanaged-same")


def _read_manifest(folder: Path) -> dict:
    try:
        return json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def folder_state(dest: Path, skill: dict) -> str:
    """missing | current | linked | outdated (earlier copy, unedited) | modified | unmanaged | foreign-link."""
    if dest.is_symlink():
        try:
            return "linked" if dest.resolve() == skill["path"].resolve() else "foreign-link"
        except OSError:
            return "foreign-link"
    if not dest.exists():
        return "missing"
    if not dest.is_dir():
        return "unmanaged"
    actual = skill_hash(dest)
    manifest = _read_manifest(dest)
    if actual == skill["hash"]:
        return "current" if manifest.get("hash") == skill["hash"] else "unmanaged-same"
    if not manifest:
        return "unmanaged"
    return "outdated" if manifest.get("hash") == actual else "modified"


def render_rule(skill: dict, skills_rel: str) -> str:
    """Cursor project rule (.mdc): applied when the agent judges the description relevant."""
    description = skill["description"]
    if validate_value(description):
        description = json.dumps(description)
    body = (f"---\ndescription: {description}\nglobs:\nalwaysApply: false\n---\n\n"
            f"# UnifiedNeuroPrep skill: {skill['name']}\n\n"
            f"Before this kind of work, read `{skills_rel}/{skill['name']}/SKILL.md` and follow it. Read the files in "
            f"its `references/` folder when SKILL.md points to them; its `scripts/` are standalone command-line "
            f"tools (usage in each file header).\n")
    content = hashlib.sha256(body.encode()).hexdigest()
    return body + (f"\n{RULE_TAG} name={skill['name']} version={__version__} hash={skill['hash'][:16]} "
                   f"content={content} -->\n")


def validate_value(value: str) -> bool:
    """True when a YAML plain scalar would be misread (needs quoting)."""
    return bool(value) and (": " in value or " #" in value or value[0] in "-?:,[]{}#&*!|>'\"%@`")


def rule_state(path: Path, expected: str) -> str:
    if not path.exists():
        return "missing"
    text = path.read_text(encoding="utf-8", errors="replace")
    if text == expected:
        return "current"
    match = re.search(re.escape(RULE_TAG) + r".*content=([0-9a-f]{64}) -->\n?$", text)
    if not match:
        return "unmanaged"
    body = text[: match.start()].removesuffix("\n")
    return "outdated" if hashlib.sha256(body.encode()).hexdigest() == match.group(1) else "modified"


def render_block(skills: list[dict], skills_rel: str) -> str:
    lines = [START, "<!-- Written by `./run.sh skills install --target codex`; this block is replaced on update. -->",
             "## UnifiedNeuroPrep skills", "",
             "Before data transfer, preprocessing or organization work with UnifiedNeuroPrep, read the matching "
             "SKILL.md below and follow it; read its `references/` files when the SKILL.md points to them.", ""]
    for skill in skills:
        summary = _summary(skill["description"])
        summary += "" if summary.endswith("...") else "."
        lines.append(f"- `{skill['name']}` (`{skills_rel}/{skill['name']}/SKILL.md`): {summary}")
    lines.append(END)
    return "\n".join(lines) + "\n"


def block_state(path: Path, block: str) -> str:
    if not path.exists():
        return "missing"
    text = path.read_text(encoding="utf-8", errors="replace")
    start, end = text.find(START), text.find(END)
    if start < 0 and end < 0:
        return "missing"
    if start < 0 or end < start or text.count(START) > 1:
        return "broken"
    return "current" if text[start:end + len(END)] + "\n" == block else "outdated"


def merge_block(text: str, block: str) -> str:
    """Replace the marked block, or append it; text outside the markers is kept as it is."""
    start, end = text.find(START), text.find(END)
    if start >= 0 and end > start:
        rest = text[end + len(END):]
        return text[:start] + block + (rest[1:] if rest.startswith("\n") else rest)
    if not text:
        return block
    return text + ("\n" if text.endswith("\n") else "\n\n") + block


# ---------------------------------------------------------------- writing

def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _install_folder(skill: dict, dest: Path, link: bool) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if link:
        _remove(dest)
        os.symlink(skill["path"].resolve(), dest, target_is_directory=True)
        return
    tmp = Path(tempfile.mkdtemp(prefix=f".{dest.name}.tmp-", dir=dest.parent))
    try:
        for rel, path in skill_entries(skill["path"], skill.get("extras", ())):
            out = tmp / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, out)
        manifest = {"tool": "unifiedneuroprep", "skill": skill["name"], "version": __version__,
                    "hash": skill["hash"], "files": skill["files"]}
        (tmp / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        old = dest.with_name(f".{dest.name}.old-{os.getpid()}")
        if dest.is_symlink():
            dest.unlink()
        elif dest.exists():
            os.replace(dest, old)
        os.replace(tmp, dest)
        _remove(old)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def _decide(state: str, force: bool, link: bool) -> tuple[str, bool]:
    """(word printed, whether to write) for a destination state."""
    if link:
        if state == "linked":
            return "up to date", False
        if state == "missing":
            return "link", True
    else:
        if state == "current":
            return "up to date", False
        if state == "unmanaged-same":
            return "add manifest", True
        if state == "missing":
            return "install", True
        if state == "outdated":
            return "update", True
    return ("replace (--force)", True) if force else (f"SKIP: exists and differs ({state}); use --force", False)


def install(targets: list[str], scope: str, home: Path, project: Path | None, source: Path | None = None,
            link: bool = False, dry_run: bool = False, force: bool = False, out=None) -> int:
    out = out or sys.stdout
    source = source or default_source()
    skills = discover(source)
    bad = [f"{s['name']}: {p}" for s in skills for p in s["problems"]]
    if bad:
        raise SkillError("invalid skill front matter:\n  " + "\n  ".join(bad))
    if link and os.name == "nt":
        print("--link is not supported on Windows; copying instead.", file=out)
        link = False
    print(f"Source: {source} ({len(skills)} skills, version {__version__})", file=out)
    skipped = 0
    planned: set[Path] = set()  # skill folders that hold this version after the run (also in a dry run)
    base = home if scope == "user" else project
    for target in targets:
        dest = destinations(target, scope, home, project)
        note = " (no rules: Cursor rules are per project; --scope project adds them)" \
            if target == "cursor" and dest["rules_dir"] is None else ""
        print(f"{target} ({scope}) -> {dest['skills_dir']}{note}", file=out)
        others = other_reads(dest["skills_dir"], base)
        present = []  # skills whose copy in this target's folder exists after the run
        for skill in skills:
            folder = dest["skills_dir"] / skill["name"]
            state = folder_state(folder, skill)
            same = [o / skill["name"] for agent, o in others if agent == target and _native(agent, o)
                    and _identical(o / skill["name"], skill, planned)]
            if scope == "user" and state == "missing" and same:
                # The agent already reads an identical copy in another folder it reads natively (Cursor:
                # ~/.agents/skills, written for Codex): a second copy would only duplicate the skill in its list.
                print(f"  {'duplicate':<12} {skill['name']:<24} {folder} not written: {AGENT_NAMES[target]} "
                      f"already reads the identical copy {same[0]}", file=out)
                continue
            word, write = _decide(state, force, link)
            mode = "link" if link else f"copy, {skill['files']} files"
            print(f"  {word:<12} {skill['name']:<24} {folder} ({mode})" if write or word == "up to date"
                  else f"  {word}: {folder}", file=out)
            skipped += not write and word != "up to date"
            if write or word == "up to date":
                planned.add(folder)
            if write or state != "missing":
                present.append(skill)
            if write and not dry_run:
                _install_folder(skill, folder, link)
        for agent, other in others:
            same = [s["name"] for s in present if _identical(other / s["name"], s, planned)]
            differ = [s["name"] for s in present if s["name"] not in same
                      and ((other / s["name"]).exists() or (other / s["name"]).is_symlink())]
            for names, how in ((same, "same content"), (differ, "different content")):
                if names:
                    print(f"  note: {AGENT_NAMES[agent]} also reads {other} ({', '.join(names)}: {how}); "
                          f"it may list {'this skill' if len(names) == 1 else 'these skills'} twice", file=out)
        skills_rel = dest["skills_dir"].relative_to(project).as_posix() if scope == "project" else ""
        if dest["rules_dir"] is not None:
            for skill in skills:
                path = dest["rules_dir"] / f"unifiedneuroprep-{skill['name']}.mdc"
                text = render_rule(skill, skills_rel)
                word, write = _decide(rule_state(path, text), force, False)
                print(f"  {word:<12} rule {skill['name']:<19} {path}" if write or word == "up to date"
                      else f"  {word}: {path}", file=out)
                skipped += not write and word != "up to date"
                if write and not dry_run:
                    _atomic_text(path, text)
        if dest["agents_md"] is not None:
            path, block = dest["agents_md"], render_block(skills, skills_rel)
            state = block_state(path, block)
            if state == "broken":
                print(f"  SKIP: {path} has unmatched {START} / {END} markers; fix them by hand", file=out)
                skipped += 1
            elif state == "current":
                print(f"  {'up to date':<12} AGENTS.md block {' ' * 13}{path}", file=out)
            else:
                existing = path.read_text(encoding="utf-8") if path.exists() else ""
                word = "add block" if START not in existing else "update block"
                print(f"  {word:<12} AGENTS.md {' ' * 14}{path} (text outside the markers is kept)", file=out)
                if not dry_run:
                    _atomic_text(path, merge_block(existing, block))
    print("Dry run: nothing was written." if dry_run else
          ("Done." if not skipped else f"Done; {skipped} item(s) skipped (see SKIP lines)."), file=out)
    return 1 if skipped else 0


def check(targets: list[str], scopes: list[str], home: Path, project: Path | None, source: Path | None = None,
          out=None) -> int:
    """Per target and scope: which skills are installed and whether they match this repository."""
    out = out or sys.stdout
    skills = discover(source or default_source())
    words = {"current": "up to date", "linked": "up to date (symlink)", "missing": "not installed",
             "outdated": "OUTDATED (earlier version)", "modified": "MODIFIED (edited after install)",
             "unmanaged": "DIFFERS (not installed by this tool)", "unmanaged-same": "same content, no manifest",
             "foreign-link": "DIFFERS (symlink elsewhere)", "broken": "BROKEN markers",
             "via": "up to date via the identical copy"}
    stale = 0
    for scope in scopes:
        for target in targets:
            if scope == "project" and project is None:
                continue
            dest = destinations(target, scope, home, project)
            note = " (no rules: Cursor rules are per project)" if target == "cursor" and scope == "user" else ""
            print(f"{target} ({scope}) {dest['skills_dir']}{note}", file=out)
            base = home if scope == "user" else project
            others = [o for agent, o in other_reads(dest["skills_dir"], base) if agent == target]
            native = [o for o in others if _native(target, o)]
            rows = []
            skills_rel = dest["skills_dir"].relative_to(project).as_posix() if scope == "project" else ""
            for skill in skills:
                folder = dest["skills_dir"] / skill["name"]
                state = folder_state(folder, skill)
                version = _read_manifest(folder).get("version", "") if state in ("outdated", "modified") else ""
                copies = [o / skill["name"] for o in others
                          if (o / skill["name"]).exists() or (o / skill["name"]).is_symlink()]
                same = [c for c in copies if _identical(c, skill, set())]
                extra = ""
                if state == "missing" and any(c.parent in native for c in same):
                    state, extra = "via", f" {next(c for c in same if c.parent in native)}"
                elif copies:
                    extra = (f"; {AGENT_NAMES[target]} also reads "
                             + ", ".join(f"{c} ({'same' if c in same else 'different'} content)" for c in copies)
                             + ("" if state == "missing" else "; it may list the skill twice"))
                rows.append((skill["name"], state, version, extra))
                if dest["rules_dir"] is not None:
                    path = dest["rules_dir"] / f"unifiedneuroprep-{skill['name']}.mdc"
                    rows.append((f"rule {skill['name']}", rule_state(path, render_rule(skill, skills_rel)), "", ""))
            if dest["agents_md"] is not None:
                rows.append(("AGENTS.md block", block_state(dest["agents_md"], render_block(skills, skills_rel)),
                             "", ""))
            for name, state, version, extra in rows:
                stale += state not in ("current", "linked", "missing", "unmanaged-same", "via")
                print(f"  {name:<28} {words[state]}{f' (installed {version})' if version else ''}{extra}", file=out)
    return 1 if stale else 0


TARGET_PATHS = {
    "claude": ("~/.claude/skills/<name>", "<project>/.claude/skills/<name>"),
    "codex": ("~/.agents/skills/<name>", "<project>/.agents/skills/<name> + AGENTS.md block"),
    "cursor": ("~/.cursor/skills/<name> (no rules; not written when ~/.agents/skills has an identical copy)",
               "<project>/.cursor/skills/<name> + .cursor/rules/unifiedneuroprep-<name>.mdc"),
}


def list_skills(source: Path | None = None, out=None) -> int:
    out = out or sys.stdout
    source = source or default_source()
    skills = discover(source)
    print(f"{len(skills)} skills in {source} (version {__version__})", file=out)
    for skill in skills:
        print(f"  {skill['name']:<24} {skill['files']:>3} files  {skill['hash'][:12]}  {_summary(skill['description'])}",
              file=out)
        for problem in skill["problems"]:
            print(f"    ! {problem}", file=out)
    print("Install targets (--scope user | --scope project):", file=out)
    for target, (user, proj) in TARGET_PATHS.items():
        print(f"  {target:<7} {user} | {proj}", file=out)
    return 1 if any(s["problems"] for s in skills) else 0


# ---------------------------------------------------------------- command line

def _project_dir(value: Path | None, required: bool) -> Path | None:
    if value is not None:
        return value.expanduser().resolve()
    if not required:
        return None
    here = Path.cwd().resolve()
    if here == _repo() or _repo() in here.parents:
        raise SkillError("the current folder is the UnifiedNeuroPrep repository; pass --project-dir DIR "
                         "(use --project-dir . to install into the repository itself)")
    return here


def run_skills(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="unifiedneuroprep skills",
                                     description="Install the UnifiedNeuroPrep coding-agent skills")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list", help="list the skills in this repository").add_argument("--source", type=Path,
                                                                                    help=argparse.SUPPRESS)
    for name in ("install", "check"):
        p = sub.add_parser(name, help="install skills for an agent" if name == "install" else
                           "show installed skills per agent and whether they are up to date")
        p.add_argument("--target", choices=TARGETS + ("all",), default="all" if name == "check" else None,
                       required=name == "install")
        p.add_argument("--scope", choices=("user", "project"),
                       help="user: your home folder (default for install, except --target cursor: project); "
                       "project: --project-dir"
                       + ("" if name == "install" else " (default: user, plus project when --project-dir is given)"))
        p.add_argument("--project-dir", type=Path, help="project folder for --scope project (default: current folder)")
        p.add_argument("--source", type=Path, help=argparse.SUPPRESS)
        if name == "install":
            p.add_argument("--link", action="store_true", help="symlink the skill folders instead of copying")
            p.add_argument("--dry-run", action="store_true", help="print the plan only")
            p.add_argument("--force", action="store_true", help="replace existing files that differ")
    args = parser.parse_args(argv)
    try:
        if args.action == "list":
            return list_skills(args.source)
        targets = list(TARGETS) if args.target == "all" else [args.target]
        home = Path.home()
        if args.action == "install":
            scope = args.scope or ("project" if args.target == "cursor" else "user")
            project = _project_dir(args.project_dir, scope == "project")
            return install(targets, scope, home, project, args.source, args.link, args.dry_run, args.force)
        if args.scope == "project":
            scopes, project = ["project"], _project_dir(args.project_dir, True)
        elif args.scope == "user":
            scopes, project = ["user"], None
        else:
            project = _project_dir(args.project_dir, False)
            scopes = ["user"] + (["project"] if project else [])
        return check(targets, scopes, home, project, args.source)
    except (OSError, SkillError) as exc:
        print(f"unifiedneuroprep skills: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(run_skills(sys.argv[1:]))

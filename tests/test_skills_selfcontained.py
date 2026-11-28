"""Each folder in skills/ must work when copied alone: generated lessons are current, every relative path a skill
names exists inside its own folder, no repository path is referenced, `./run.sh` appears only in the optional CLI
section of SKILL.md, and the front matter is valid. Also checks the Claude Code plugin marketplace file."""
from pathlib import Path
import json
import re
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
SKILLS = REPO / "skills"
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "src"))
import build_skill_refs as refs  # noqa: E402
from unifiedneuroprep import agent_skills as sk  # noqa: E402

OPTIONAL_HEADING = "## Optional: with the UnifiedNeuroPrep CLI"
REPO_DIRS = ("docs", "pipelines", "examples", "src", "tools")
# A path token starts after whitespace, a quote, a bracket or a backtick, never inside a longer path or a URL.
_START = r"(?<![\w./$<{~@:-])"
_SKILL_PATH = re.compile(_START + r"((?:references|scripts|assets)/[\w.\-/]*)")
_REPO_PATH = re.compile(_START + r"((?:" + "|".join(REPO_DIRS) + r")/[\w.\-/*{}<>]*)")
_LINK = re.compile(r"\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def skill_folders():
    return [p for p in sorted(SKILLS.iterdir()) if p.is_dir() and not p.name.startswith((".", "_"))]


def markdown_files(folder: Path):
    """Hand-written .md files of a skill (generated lessons files quote the shared source and are exempt)."""
    return [p for p in sorted(folder.rglob("*.md")) if "__pycache__" not in p.parts and not refs.is_generated(p)]


def _exists(target: str, md: Path, folder: Path) -> bool:
    target = target.rstrip("/.,:;)")
    if not target:
        return True
    for base in (folder, md.parent):
        path = (base / target).resolve()
        if path.exists() and (path == folder.resolve() or folder.resolve() in path.parents):
            return True
    return False


def path_problems(folder: Path) -> list[str]:
    """Relative paths that do not exist inside the skill folder, and references to repository paths."""
    problems = []
    for md in markdown_files(folder):
        rel = md.relative_to(folder)
        for number, line in enumerate(md.read_text(encoding="utf-8").splitlines(), start=1):
            for match in _REPO_PATH.finditer(line):
                problems.append(f"{rel}:{number}: repository path {match.group(1)!r} (copy what is needed into the "
                                f"skill folder)")
            for match in _SKILL_PATH.finditer(line):
                if not _exists(match.group(1), md, folder):
                    problems.append(f"{rel}:{number}: {match.group(1)!r} does not exist in the skill folder")
            for match in _LINK.finditer(line):
                target = match.group(1).split("#", 1)[0]
                if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target):
                    continue
                if not _exists(target, md, folder):
                    problems.append(f"{rel}:{number}: link target {target!r} is not inside the skill folder")
    return problems


def run_sh_problems(skill_md: Path) -> list[str]:
    """`./run.sh` outside the optional CLI section, and a missing, repeated or not-last optional section."""
    lines = skill_md.read_text(encoding="utf-8").splitlines()
    headings, fence = [], False
    for number, line in enumerate(lines, start=1):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and line.startswith("## "):
            headings.append((number, line.rstrip()))
    optional = [number for number, line in headings if line == OPTIONAL_HEADING]
    if len(optional) != 1:
        return [f"SKILL.md needs exactly one '{OPTIONAL_HEADING}' section (found {len(optional)})"]
    problems = []
    if headings[-1][0] != optional[0]:
        problems.append(f"'{OPTIONAL_HEADING}' must be the last '## ' section (line {headings[-1][0]} follows it)")
    for number, line in enumerate(lines[:optional[0] - 1], start=1):
        if "./run.sh" in line:
            problems.append(f"SKILL.md:{number}: ./run.sh outside the optional CLI section")
    return problems


class GeneratedReferencesTest(unittest.TestCase):
    def test_generated_files_are_current(self):
        result = subprocess.run([sys.executable, str(REPO / "tools" / "build_skill_refs.py"), "--check"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_every_skill_has_a_section_mapping(self):
        for folder in refs.skill_folders():
            self.assertIn(folder.name, refs.SKILL_SECTIONS, f"add skills/{folder.name} to SKILL_SECTIONS")

    def test_index_lines_point_at_lesson_rows(self):
        for folder in refs.skill_folders():
            lines = (folder / refs.LESSONS_REL).read_text(encoding="utf-8").splitlines()
            index = (folder / refs.INDEX_REL).read_text(encoding="utf-8")
            numbers = set()
            for row in index.split("## By tool or topic", 1)[1].split("## By section", 1)[0].splitlines():
                if row.startswith("| ") and not row.startswith(("| Topic", "| ---")):
                    numbers.update(int(n) for n in row.rsplit("|", 2)[1].split())
            self.assertTrue(numbers, folder.name)
            for number in numbers:
                row = lines[number - 1]
                self.assertTrue(row.startswith("| ") and not row.startswith(("| What can go wrong", "| ---")),
                                f"{folder.name} line {number}: {row[:60]}")

    def test_all_sections_resolve_and_qc_review_holds_every_row(self):
        source = refs.SOURCE.read_text(encoding="utf-8")
        refs.resolve_sections(source)
        qc = refs.REPO / "skills" / "qc-review" / refs.LESSONS_REL
        if qc.is_file():
            self.assertEqual(len(refs.lessons_index.lesson_rows(qc.read_text(encoding="utf-8"))),
                             len(refs.lessons_index.lesson_rows(source)))

    def test_small_fixture(self):
        text = ("# L\n\nintro\n\n## Inputs and study design\n\n| What can go wrong | What to check or do |\n"
                "| --- | --- |\n| A file is truncated. | Run gzip -t after the download. |\n\n"
                "## sMRI and FreeSurfer\n\n| What can go wrong | What to check or do |\n| --- | --- |\n"
                "| recon-all stops. | Check the log. |\n\nTrailing note with ./run.sh qc.\n")
        sections = {key: [f"## {title}"] for key, title in refs.SECTIONS.items()}
        found = refs.split_sections(text)
        sections["inputs"] = found["Inputs and study design"]
        sections["smri"] = found["sMRI and FreeSurfer"]
        lessons = refs.build_lessons("mri-preprocessing", sections)
        self.assertIn(refs.MARKER, lessons)
        self.assertIn("| recon-all stops. | Check the log. |", lessons)
        self.assertNotIn("Trailing note", lessons)
        index = refs.build_index("mri-preprocessing", lessons)
        number = lessons.splitlines().index("| recon-all stops. | Check the log. |") + 1
        self.assertIn(f"| FreeSurfer (recon-all, aseg, surfaces) | 1 | {number} |", index)

    def test_hand_written_lessons_are_renamed(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "skills" / "demo"
            (folder / "references").mkdir(parents=True)
            (folder / "SKILL.md").write_text("---\nname: demo\ndescription: Demo.\n---\n")
            (folder / refs.LESSONS_REL).write_text("# My notes\n")
            self.assertEqual(refs.hand_written(Path(tmp) / "skills"), [folder / refs.LESSONS_REL])
            (folder / refs.LESSONS_REL).write_text(f"# Lessons\n\n{refs.MARKER}.\n")
            self.assertEqual(refs.hand_written(Path(tmp) / "skills"), [])


class SelfContainedSkillsTest(unittest.TestCase):
    def test_every_folder_is_a_skill_with_valid_front_matter(self):
        for folder in skill_folders():
            with self.subTest(skill=folder.name):
                self.assertEqual(sk.validate_skill(folder), [])

    def test_paths_stay_inside_the_skill_folder(self):
        for folder in skill_folders():
            with self.subTest(skill=folder.name):
                problems = path_problems(folder)
                self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_run_sh_only_in_the_optional_section(self):
        for folder in skill_folders():
            if not (folder / "SKILL.md").is_file():
                continue
            with self.subTest(skill=folder.name):
                problems = run_sh_problems(folder / "SKILL.md")
                self.assertEqual(problems, [], "\n" + "\n".join(problems))

    def test_checkers_on_a_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "demo"
            (folder / "references").mkdir(parents=True)
            (folder / "references" / "a.md").write_text("See [b](b.md) and `references/a.md`.\n")
            (folder / "references" / "b.md").write_text("ok\n")
            (folder / "SKILL.md").write_text(
                "---\nname: demo\ndescription: Demo.\n---\n\n# Demo\n\nRead `references/a.md`, "
                "`references/missing.md` and docs/LESSONS.md; see https://example.org/docs/x and "
                "[other](../other/SKILL.md).\nRun ./run.sh plan.\n\n## Steps\n\n```\n## not a heading\n```\n\n"
                f"{OPTIONAL_HEADING}\n\n`./run.sh run project.toml`\n")
            problems = "\n".join(path_problems(folder))
            self.assertIn("references/missing.md", problems)
            self.assertIn("'docs/LESSONS.md'", problems)
            self.assertIn("../other/SKILL.md", problems)
            self.assertNotIn("example.org", problems)
            self.assertNotIn("references/a.md'", problems)
            self.assertEqual(len(path_problems(folder)), 3, problems)
            self.assertEqual(run_sh_problems(folder / "SKILL.md"), ["SKILL.md:9: ./run.sh outside the optional CLI section"])


class PluginMarketplaceTest(unittest.TestCase):
    def test_marketplace_lists_every_skill(self):
        data = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertTrue(data["name"] and data["owner"]["name"])
        names = [entry["name"] for entry in data["plugins"]]
        self.assertEqual(len(names), len(set(names)))
        for entry in data["plugins"]:
            self.assertRegex(entry["name"], r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
            self.assertTrue(entry["source"].startswith("./") and ".." not in entry["source"], entry["source"])
            self.assertTrue((REPO / entry["source"]).is_dir(), entry["source"])
        singles = {entry["name"] for entry in data["plugins"] if entry["name"] != refs.BUNDLE_NAME}
        self.assertEqual(singles, {folder.name for folder in refs.skill_folders()})
        for name in singles:
            self.assertTrue((SKILLS / name / "SKILL.md").is_file(), name)


if __name__ == "__main__":
    unittest.main()

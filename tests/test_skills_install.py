"""./run.sh skills: install, check and list the coding-agent skills (temporary HOME and project folders only)."""
from pathlib import Path
import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import agent_skills as sk
from unifiedneuroprep import cli

REPO_SKILLS = Path(__file__).resolve().parents[1] / "skills"


def _skill(root: Path, name: str, text: str = "Do the thing.") -> Path:
    folder = root / name
    (folder / "scripts").mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Example skill {name}. Use for tests.\n---\n\n"
                                     f"# {name}\n\n{text}\n")
    (folder / "scripts" / "tool.py").write_text("print('hi')\n")
    (folder / "scripts" / "__pycache__").mkdir()
    (folder / "scripts" / "__pycache__" / "tool.cpython-312.pyc").write_bytes(b"\0")
    return folder


class SkillsInstallTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.home, self.project, self.source = root / "home", root / "project", root / "src_skills"
        self.home.mkdir()
        self.project.mkdir()
        _skill(self.source, "alpha-skill")
        _skill(self.source, "beta")

    def tearDown(self):
        self._tmp.cleanup()

    def install(self, targets, scope="user", **kw):
        out = io.StringIO()
        code = sk.install(targets, scope, self.home, self.project if scope == "project" else None, self.source,
                          out=out, **kw)
        return code, out.getvalue()

    def check(self, targets=("claude", "codex", "cursor"), scopes=("user", "project")):
        out = io.StringIO()
        code = sk.check(list(targets), list(scopes), self.home, self.project, self.source, out=out)
        return code, out.getvalue()

    # ------------------------------------------------------------------ the repository's own skills

    def test_repository_skills_are_valid(self):
        skills = sk.discover(REPO_SKILLS)
        names = {s["name"] for s in skills}
        self.assertLessEqual({"data-transfer", "mri-preprocessing", "mri-data-organization", "qc-review",
                              "dwi-preprocessing", "eeg-preprocessing", "flair-wmh"}, names)
        self.assertEqual(names, {p.name for p in REPO_SKILLS.iterdir() if (p / "SKILL.md").is_file()})
        for skill in skills:
            self.assertEqual(skill["problems"], [], skill["name"])
            self.assertLessEqual(len(skill["description"]), 1024)

    def test_validation_flags_bad_front_matter(self):
        bad = self.source / "Bad_Name"
        bad.mkdir()
        (bad / "SKILL.md").write_text("---\nname: Bad_Name\ndescription: has: a colon\n---\nbody\n")
        problems = " ".join(sk.validate_skill(bad))
        self.assertIn("lowercase", problems)
        self.assertIn("quoted", problems)
        with self.assertRaises(sk.SkillError):
            self.install(["claude"])

    # ------------------------------------------------------------------ targets

    def test_claude_user_copy_with_manifest(self):
        code, text = self.install(["claude"])
        self.assertEqual(code, 0, text)
        dest = self.home / ".claude" / "skills" / "alpha-skill"
        self.assertTrue((dest / "SKILL.md").is_file())
        self.assertTrue((dest / "scripts" / "tool.py").is_file())
        self.assertFalse((dest / "scripts" / "__pycache__").exists())
        manifest = json.loads((dest / sk.MANIFEST).read_text())
        self.assertEqual(manifest["hash"], sk.skill_hash(self.source / "alpha-skill"))
        self.assertEqual(manifest["version"], sk.__version__)
        self.assertIn("up to date", self.install(["claude"])[1])

    def test_installed_copy_carries_only_the_skill_folder(self):
        # Repository files next to the skills folder (docs/LESSONS.md) are no longer copied into a skill.
        docs = self.source.parent / "docs"
        docs.mkdir()
        (docs / "LESSONS.md").write_text("# Lessons\n\n| Problem | Fix |\n")
        (self.source / "beta" / "references").mkdir()
        (self.source / "beta" / "references" / "lessons.md").write_text("# Lessons for beta\n")
        code, text = self.install(["claude"])
        self.assertEqual(code, 0, text)
        dest = self.home / ".claude" / "skills"
        self.assertEqual((dest / "beta" / "references" / "lessons.md").read_text(), "# Lessons for beta\n")
        for name in ("alpha-skill", "beta"):
            self.assertFalse((dest / name / "references" / "repo-lessons.md").exists(), name)
        self.assertIn("up to date", self.install(["claude"])[1])

    def test_update_removes_files_of_an_earlier_copy(self):
        # An unedited earlier copy that still carries the old bundled repo-lessons.md is updated without --force,
        # and the stale file disappears.
        dest = self.home / ".claude" / "skills" / "beta"
        self.assertEqual(self.install(["claude"])[0], 0)
        (dest / "references").mkdir()
        (dest / "references" / "repo-lessons.md").write_text("old\n")
        manifest = json.loads((dest / sk.MANIFEST).read_text())
        manifest["hash"] = sk.skill_hash(dest)
        (dest / sk.MANIFEST).write_text(json.dumps(manifest))
        code, text = self.install(["claude"])
        self.assertEqual(code, 0, text)
        self.assertIn("update", text)
        self.assertFalse((dest / "references" / "repo-lessons.md").exists())

    def test_repository_qc_review_skill_installs(self):
        out = io.StringIO()
        code = sk.install(["claude", "codex"], "user", self.home, None, REPO_SKILLS, out=out)
        self.assertEqual(code, 0, out.getvalue())
        for folder in (".claude/skills", ".agents/skills"):
            dest = self.home / folder / "qc-review"
            for name in ("SKILL.md", "references/flag_guide.md", "references/lessons.md", "references/lessons-index.md",
                         "scripts/qc_review_list.py", "scripts/check_arrays.py"):
                self.assertTrue((dest / name).is_file(), f"{folder}/qc-review/{name}")
            self.assertEqual(json.loads((dest / sk.MANIFEST).read_text())["hash"],
                             sk.skill_hash(REPO_SKILLS / "qc-review"))
        out = io.StringIO()
        sk.check(["claude"], ["user"], self.home, self.project, REPO_SKILLS, out=out)
        self.assertRegex(out.getvalue(), r"qc-review.*up to date")

    def test_repository_skills_carry_generated_lessons(self):
        for skill in sk.discover(REPO_SKILLS):
            files = {rel for rel, _ in sk.skill_entries(skill["path"])}
            self.assertIn("references/lessons.md", files, skill["name"])
            self.assertIn("references/lessons-index.md", files, skill["name"])
            self.assertFalse(any(rel.startswith("references/repo-lessons") for rel in files), skill["name"])

    def test_claude_project_scope(self):
        code, _ = self.install(["claude"], scope="project")
        self.assertEqual(code, 0)
        self.assertTrue((self.project / ".claude" / "skills" / "beta" / "SKILL.md").is_file())
        self.assertFalse((self.home / ".claude").exists())

    def test_codex_user_and_project_agents_md_block(self):
        self.assertEqual(self.install(["codex"])[0], 0)
        self.assertTrue((self.home / ".agents" / "skills" / "beta" / "SKILL.md").is_file())
        self.assertFalse((self.home / "AGENTS.md").exists())
        agents = self.project / "AGENTS.md"
        agents.write_text("# My rules\n\nKeep this.\n")
        code, text = self.install(["codex"], scope="project")
        self.assertEqual(code, 0, text)
        merged = agents.read_text()
        self.assertTrue(merged.startswith("# My rules\n\nKeep this.\n"))
        self.assertEqual(merged.count(sk.START), 1)
        self.assertIn(".agents/skills/alpha-skill/SKILL.md", merged)
        # A changed skill replaces only the marked block; text around it stays.
        agents.write_text(merged + "\nAfter block.\n")
        _skill(self.source, "gamma-x")
        self.install(["codex"], scope="project")
        again = agents.read_text()
        self.assertEqual(again.count(sk.START), 1)
        self.assertIn("gamma-x", again)
        self.assertTrue(again.startswith("# My rules\n\nKeep this.\n"))
        self.assertTrue(again.endswith("\nAfter block.\n"))

    def test_codex_broken_markers_are_left_alone(self):
        agents = self.project / "AGENTS.md"
        agents.write_text(f"mine\n{sk.START}\nno end\n")
        code, text = self.install(["codex"], scope="project")
        self.assertEqual(code, 1)
        self.assertIn("unmatched", text)
        self.assertEqual(agents.read_text(), f"mine\n{sk.START}\nno end\n")

    def test_cursor_rules_and_skills(self):
        code, text = self.install(["cursor"], scope="project")
        self.assertEqual(code, 0, text)
        rule = self.project / ".cursor" / "rules" / "unifiedneuroprep-alpha-skill.mdc"
        body = rule.read_text()
        self.assertTrue(body.startswith("---\ndescription: Example skill alpha-skill. Use for tests.\n"
                                        "globs:\nalwaysApply: false\n---\n"))
        self.assertIn(".cursor/skills/alpha-skill/SKILL.md", body)
        self.assertTrue((self.project / ".cursor" / "skills" / "alpha-skill" / "SKILL.md").is_file())
        self.assertIn("up to date", self.install(["cursor"], scope="project")[1])
        self.assertFalse((self.home / ".cursor").exists())

    def test_cursor_project_scope_unchanged_next_to_codex_copies(self):
        # Project scope still writes every Cursor copy and rule; an identical .agents/skills copy is only noted.
        self.assertEqual(self.install(["codex"], scope="project")[0], 0)
        code, text = self.install(["cursor"], scope="project")
        self.assertEqual(code, 0, text)
        self.assertNotIn("duplicate ", text)
        self.assertIn(f"note: Cursor also reads {self.project / '.agents' / 'skills'} (alpha-skill, beta: same content)",
                      text)
        for name in ("alpha-skill", "beta"):
            self.assertTrue((self.project / ".cursor" / "skills" / name / "SKILL.md").is_file())
            self.assertTrue((self.project / ".cursor" / "rules" / f"unifiedneuroprep-{name}.mdc").is_file())

    def test_cursor_user_scope(self):
        code, text = self.install(["cursor"])
        self.assertEqual(code, 0, text)
        self.assertIn("no rules: Cursor rules are per project", text)
        dest = self.home / ".cursor" / "skills" / "beta"
        self.assertTrue((dest / "SKILL.md").is_file())
        self.assertEqual(json.loads((dest / sk.MANIFEST).read_text())["hash"], sk.skill_hash(self.source / "beta"))
        self.assertFalse((self.home / ".cursor" / "rules").exists())
        self.assertFalse(self.project.joinpath(".cursor").exists())
        code, text = self.install(["cursor"])
        self.assertEqual(code, 0, text)
        self.assertEqual(text.count("up to date"), 2)
        self.assertNotIn("install ", text)
        code, text = self.check(["cursor"], ["user"])
        self.assertEqual(code, 0, text)
        self.assertIn("cursor (user)", text)
        self.assertNotIn("rule ", text)
        self.assertNotIn("not installed", text)
        # A changed skill: check reports the copy as outdated, install updates it.
        (self.source / "beta" / "SKILL.md").write_text((self.source / "beta" / "SKILL.md").read_text() + "More.\n")
        code, text = self.check(["cursor"], ["user"])
        self.assertEqual(code, 1)
        self.assertIn("OUTDATED", text)
        self.assertIn("update", self.install(["cursor"])[1])
        self.assertEqual(self.check(["cursor"], ["user"])[0], 0)

    def test_cursor_user_scope_skips_identical_codex_copy(self):
        self.assertEqual(self.install(["codex"])[0], 0)
        code, text = self.install(["cursor"])
        self.assertEqual(code, 0, text)
        self.assertIn("duplicate", text)
        self.assertIn(f"already reads the identical copy {self.home / '.agents' / 'skills' / 'beta'}", text)
        self.assertFalse((self.home / ".cursor" / "skills").exists())
        code, text = self.check(["cursor"], ["user"])
        self.assertEqual(code, 0, text)
        self.assertIn("up to date via the identical copy", text)
        self.assertNotIn("not installed", text)
        # A differing Codex copy is not used: the Cursor copy is written and the duplicate is noted.
        edited = self.home / ".agents" / "skills" / "beta" / "SKILL.md"
        edited.write_text(edited.read_text() + "my note\n")
        code, text = self.install(["cursor"])
        self.assertEqual(code, 0, text)
        self.assertTrue((self.home / ".cursor" / "skills" / "beta" / "SKILL.md").is_file())
        self.assertFalse((self.home / ".cursor" / "skills" / "alpha-skill").exists())
        self.assertIn("(beta: different content)", text)
        self.assertIn("my note", edited.read_text())
        self.assertIn("different content", self.check(["cursor"], ["user"])[1])

    def test_cursor_user_scope_writes_copy_next_to_claude_copy(self):
        # .claude/skills is read by Cursor only for compatibility: the Cursor copy is still written, with a note.
        self.install(["claude"])
        code, text = self.install(["cursor"])
        self.assertEqual(code, 0, text)
        self.assertTrue((self.home / ".cursor" / "skills" / "beta" / "SKILL.md").is_file())
        self.assertIn(f"Cursor also reads {self.home / '.claude' / 'skills'} (alpha-skill, beta: same content)", text)
        self.assertIn("it may list the skill twice", self.check(["cursor"], ["user"])[1])

    def test_all_targets_user_scope_include_cursor(self):
        code, text = self.install(list(sk.TARGETS), dry_run=True)
        self.assertEqual(code, 0, text)
        self.assertIn("cursor (user)", text)
        self.assertEqual(text.count("duplicate"), 2)  # planned Codex copies count in a dry run
        self.assertEqual(list(self.home.iterdir()), [])
        code, text = self.install(list(sk.TARGETS))
        self.assertEqual(code, 0, text)
        self.assertIn("cursor (user)", text)
        self.assertEqual(text.count("duplicate"), 2)
        self.assertTrue((self.home / ".claude" / "skills" / "beta").is_dir())
        self.assertTrue((self.home / ".agents" / "skills" / "beta").is_dir())
        self.assertFalse((self.home / ".cursor").exists())
        code, text = self.check(list(sk.TARGETS), ["user"])
        self.assertEqual(code, 0, text)
        self.assertIn("cursor (user)", text)
        self.assertNotIn("not installed", text)
        # Re-install: nothing new, still no Cursor copy.
        code, text = self.install(list(sk.TARGETS))
        self.assertEqual(code, 0, text)
        self.assertEqual(text.count("up to date"), 4)
        self.assertFalse((self.home / ".cursor").exists())
        # Codex installed after Cursor: the Codex copy is still written, the duplicate is noted.
        home2 = self.home.parent / "home2"
        home2.mkdir()
        out = io.StringIO()
        sk.install(["cursor"], "user", home2, None, self.source, out=io.StringIO())
        self.assertEqual(sk.install(["codex"], "user", home2, None, self.source, out=out), 0)
        self.assertTrue((home2 / ".agents" / "skills" / "beta").is_dir())
        self.assertIn(f"note: Cursor also reads {home2 / '.cursor' / 'skills'}", out.getvalue())

    def test_link_mode(self):
        if os.name == "nt":
            self.skipTest("symlinks are not used on Windows")
        self.assertEqual(self.install(["claude"], link=True)[0], 0)
        dest = self.home / ".claude" / "skills" / "beta"
        self.assertTrue(dest.is_symlink())
        self.assertEqual(dest.resolve(), (self.source / "beta").resolve())
        self.assertFalse((self.source / "beta" / sk.MANIFEST).exists())
        self.assertIn("up to date (symlink)", self.check(["claude"], ["user"])[1])

    # ------------------------------------------------------------------ dry run, overwrite rules

    def test_dry_run_writes_nothing(self):
        code, text = self.install(list(sk.TARGETS), scope="project", dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn("Dry run: nothing was written.", text)
        self.assertIn("install", text)
        self.assertEqual(list(self.project.iterdir()), [])
        self.assertEqual(list(self.home.iterdir()), [])

    def test_no_overwrite_without_force(self):
        dest = self.home / ".claude" / "skills" / "beta"
        dest.mkdir(parents=True)
        (dest / "SKILL.md").write_text("my own skill\n")
        code, text = self.install(["claude"])
        self.assertEqual(code, 1)
        self.assertIn("SKIP: exists and differs", text)
        self.assertEqual((dest / "SKILL.md").read_text(), "my own skill\n")
        self.assertTrue((self.home / ".claude" / "skills" / "alpha-skill" / "SKILL.md").is_file())
        rule = self.project / ".cursor" / "rules" / "unifiedneuroprep-beta.mdc"
        rule.parent.mkdir(parents=True)
        rule.write_text("my rule\n")
        self.assertEqual(self.install(["cursor"], scope="project")[0], 1)
        self.assertEqual(rule.read_text(), "my rule\n")

    def test_force_replaces(self):
        dest = self.home / ".claude" / "skills" / "beta"
        dest.mkdir(parents=True)
        (dest / "SKILL.md").write_text("my own skill\n")
        (dest / "extra.txt").write_text("old\n")
        code, text = self.install(["claude"], force=True)
        self.assertEqual(code, 0, text)
        self.assertIn("replace (--force)", text)
        self.assertIn("Example skill beta", (dest / "SKILL.md").read_text())
        self.assertFalse((dest / "extra.txt").exists())
        self.assertEqual([p.name for p in dest.parent.iterdir() if p.name.startswith(".")], [])

    def test_unedited_earlier_copy_is_updated_edited_copy_is_kept(self):
        self.install(["claude"])
        (self.source / "beta" / "SKILL.md").write_text(
            (self.source / "beta" / "SKILL.md").read_text() + "New line.\n")
        code, text = self.check(["claude"], ["user"])
        self.assertEqual(code, 1)
        self.assertIn("OUTDATED", text)
        code, text = self.install(["claude"])
        self.assertEqual(code, 0, text)
        self.assertIn("update", text)
        self.assertIn("New line.", (self.home / ".claude" / "skills" / "beta" / "SKILL.md").read_text())
        edited = self.home / ".claude" / "skills" / "alpha-skill" / "SKILL.md"
        edited.write_text(edited.read_text() + "my note\n")
        self.assertIn("MODIFIED", self.check(["claude"], ["user"])[1])
        self.assertEqual(self.install(["claude"])[0], 1)
        self.assertIn("my note", edited.read_text())

    # ------------------------------------------------------------------ check

    def test_check_up_to_date_and_outdated(self):
        code, text = self.check()
        self.assertEqual(code, 0)
        self.assertIn("not installed", text)
        self.install(["claude", "codex"])
        self.install(list(sk.TARGETS), scope="project")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertNotIn("not installed", text)
        self.assertIn("AGENTS.md block", text)
        self.assertIn("rule beta", text)
        (self.source / "beta" / "scripts" / "tool.py").write_text("print('changed')\n")
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertGreaterEqual(text.count("OUTDATED"), 5)  # 5 copies + the cursor rule
        self.assertIn("installed 0.1.0", text)

    # ------------------------------------------------------------------ command line

    def test_cli_with_patched_home(self):
        out = io.StringIO()
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}), \
                contextlib.redirect_stdout(out):
            code = cli.main(["skills", "install", "--target", "claude", "--source", str(self.source), "--dry-run"])
            self.assertEqual(code, 0)
            self.assertEqual(cli.main(["skills", "install", "--target", "all", "--scope", "project",
                                       "--project-dir", str(self.project), "--source", str(self.source)]), 0)
            self.assertEqual(cli.main(["skills", "check", "--project-dir", str(self.project),
                                       "--source", str(self.source)]), 0)
            self.assertEqual(cli.main(["skills", "list"]), 0)
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertTrue((self.project / ".agents" / "skills" / "beta").is_dir())
        self.assertIn("mri-preprocessing", out.getvalue())
        out = io.StringIO()
        with patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)}), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["skills", "install", "--target", "cursor", "--scope", "user",
                                       "--source", str(self.source)]), 0)
            self.assertEqual(cli.main(["skills", "check", "--target", "cursor", "--scope", "user",
                                       "--source", str(self.source)]), 0)
            self.assertEqual(cli.main(["skills", "list", "--source", str(self.source)]), 0)
        self.assertTrue((self.home / ".cursor" / "skills" / "beta" / "SKILL.md").is_file())
        self.assertIn("per project", out.getvalue())
        self.assertIn("~/.cursor/skills/<name>", out.getvalue())

    def test_project_scope_refuses_repository_cwd_by_default(self):
        with patch("unifiedneuroprep.agent_skills.Path.cwd", return_value=REPO_SKILLS.parent):
            with self.assertRaises(sk.SkillError):
                sk._project_dir(None, True)
        self.assertEqual(sk._project_dir(self.project, True), self.project.resolve())


if __name__ == "__main__":
    unittest.main()

"""The website's Known problems page stays in step with docs/LESSONS.md."""

import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "website"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_lessons_data", REPO / "tools" / "build_lessons_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def table_rows(markdown):
    rows = []
    for line in markdown.splitlines():
        if line.startswith("|") and not line.startswith("| ---") and not line.startswith("| What can go wrong"):
            rows.append(line)
    return rows


class LessonsDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.builder = load_builder()
        cls.markdown = (REPO / "docs" / "LESSONS.md").read_text(encoding="utf-8")
        cls.lessons = cls.builder.parse(cls.markdown)
        cls.builder.check_overrides(cls.lessons)

    def test_generated_file_matches_lessons_md(self):
        current = (SITE / "lessons-data.js").read_text(encoding="utf-8")
        self.assertEqual(current, self.builder.render(self.markdown),
                         "website/lessons-data.js is out of date with docs/LESSONS.md; "
                         "run: python3 tools/build_lessons_data.py")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.builder.main(["--check"]), 0)
        # Any edit of a lesson changes the generated file, so a stale copy fails the comparison above.
        edited = self.markdown.replace("| A compressed image is present but truncated. |",
                                       "| A compressed image is present but cut short. |")
        self.assertNotEqual(edited, self.markdown)
        self.assertNotEqual(self.builder.render(edited), current)

    def test_every_row_is_kept_verbatim(self):
        rows = table_rows(self.markdown)
        self.assertEqual(len(self.lessons), len(rows))
        for lesson, row in zip(self.lessons, rows):
            symptom, action = self.builder.split_row(row)
            self.assertEqual(lesson["symptom"], symptom)
            rebuilt = " ".join(part for part in (lesson["why"], lesson["fix"]) if part)
            if lesson["ref"]:
                rebuilt += " (" + lesson["ref"] + ")"
            self.assertEqual(rebuilt, action, f"lesson {lesson['n']} changed its text")
            self.assertTrue(lesson["fix"], f"lesson {lesson['n']} has no fix")

    def test_facets_are_known_and_all_used(self):
        modalities = {key for key, _ in self.builder.MODALITIES}
        stages = {key for key, _ in self.builder.STAGES}
        for lesson in self.lessons:
            self.assertTrue(lesson["modalities"])
            self.assertLessEqual(set(lesson["modalities"]), modalities)
            self.assertIn(lesson["stage"], stages)
            if "general" in lesson["modalities"]:
                self.assertEqual(lesson["modalities"], ["general"])
        self.assertEqual({m for lesson in self.lessons for m in lesson["modalities"]}, modalities)
        self.assertEqual({lesson["stage"] for lesson in self.lessons}, stages)
        self.assertEqual(len({lesson["id"] for lesson in self.lessons}), len(self.lessons))

    def test_split_and_mapping_rules(self):
        b = self.builder
        self.assertEqual(b.split_row(r"| a `x \| y` b | fix |"), ["a `x | y` b", "fix"])
        self.assertEqual(b.sentences("Use e.g. `a. B` here. Then (see x. Y) go. Done"),
                         ["Use e.g. `a. B` here.", "Then (see x. Y) go.", "Done"])
        self.assertEqual(b.split_fix("The cache is stale. Remove it first."),
                         ("The cache is stale.", "Remove it first."))
        self.assertEqual(b.split_fix("These are transient: retry once."), ("", "These are transient: retry once."))
        self.assertEqual(b.split_fix("It only describes."), ("", "It only describes."))
        md = ("## Scheduling, reruns and job scripts\n\n| What can go wrong | What to check or do |\n| --- | --- |\n"
              "| An upload stalls. | Restart it. (PL 1) |\n| A BOLD job dies. | Check it. |\n")
        first, second = b.parse(md)
        self.assertEqual((first["stage"], first["modalities"], first["ref"]), ("transfer", ["general"], "PL 1"))
        self.assertEqual((second["stage"], second["modalities"]), ("scheduler", ["fmri"]))
        with self.assertRaises(ValueError):
            b.parse("## A new section\n| x | y |\n")

    def test_generated_data_is_plain_json(self):
        text = (SITE / "lessons-data.js").read_text(encoding="utf-8")
        payload = text[text.index("=") + 1:].strip().rstrip(";")
        data = json.loads(payload)
        self.assertEqual(len(data["lessons"]), len(self.lessons))


class LessonsPageTest(unittest.TestCase):
    def test_page_links_and_cache_tags(self):
        page = (SITE / "lessons.html").read_text(encoding="utf-8")
        for script in ("site.js", "lessons-data.js", "lessons.js"):
            self.assertRegex(page, rf'<script src="{re.escape(script)}\?v=[\w.-]+"></script>')
        self.assertRegex(page, r'<link rel="stylesheet" href="site\.css\?v=[\w.-]+">')
        self.assertIn('id="lessons-app"', page)
        self.assertIn('href="lessons.html"', (SITE / "questions.html").read_text(encoding="utf-8"))
        self.assertIn('class="page-link" href="lessons.html"', (SITE / "index.html").read_text(encoding="utf-8"))
        css = (SITE / "site.css").read_text(encoding="utf-8")
        self.assertEqual(css.count("/* lessons page */"), 1)
        self.assertEqual(css.count("/* end lessons page */"), 1)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_page_logic_in_node(self):
        result = subprocess.run(["node", str(REPO / "tests" / "lessons_page_check.js")],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "ok")


if __name__ == "__main__":
    unittest.main()

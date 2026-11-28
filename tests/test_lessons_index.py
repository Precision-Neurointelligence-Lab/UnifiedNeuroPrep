import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import build_lessons_index as idx  # noqa: E402


class LessonsIndexTests(unittest.TestCase):
    def test_index_is_current(self):
        result = subprocess.run([sys.executable, str(REPO / "tools" / "build_lessons_index.py"), "--check"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_listed_lines_are_lesson_rows(self):
        lines = (REPO / "docs" / "LESSONS.md").read_text(encoding="utf-8").splitlines()
        rows = idx.lesson_rows("\n".join(lines))
        self.assertGreater(len(rows), 100)
        for number, _section, symptom, row in rows:
            self.assertEqual(lines[number - 1], row)
            self.assertTrue(row.startswith("| ") and symptom)

    def test_every_topic_matches_some_row(self):
        text = idx.build((REPO / "docs" / "LESSONS.md").read_text(encoding="utf-8"))
        for topic, _ in idx.TOPICS:
            line = next(item for item in text.splitlines() if item.startswith(f"| {topic} |"))
            self.assertNotIn("| 0 |", line, topic)

    def test_small_fixture(self):
        text = "# L\n\n## Resting fMRI\n\n| What can go wrong | What to check or do |\n| --- | --- |\n" \
               "| fMRIPrep stops. | Check the log. |\n"
        built = idx.build(text)
        self.assertIn("| fMRIPrep | 1 | 7 |", built)
        self.assertIn("| Resting fMRI | 1 | 7-7 |", built)


if __name__ == "__main__":
    unittest.main()

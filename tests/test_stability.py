"""Every CLI command, processing route, workbench action and MCP tool has a stability tier; docs/STABILITY.md is
generated from src/unifiedneuroprep/data/stability.toml."""
import contextlib
import inspect
import io
from pathlib import Path
import re
import unittest

from unifiedneuroprep import cli, stability, web
from unifiedneuroprep.mcp import McpServer
from unifiedneuroprep.workflow import BACKENDS

REPO = Path(__file__).resolve().parents[1]


def cli_commands() -> set[str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
        cli.main(["--help"])
    return set(re.search(r"\{([a-z,-]+)\}", out.getvalue()).group(1).split(","))


class StabilityTest(unittest.TestCase):
    def test_every_cli_command_has_a_tier(self):
        self.assertEqual(cli_commands(), set(stability.entries("cli")))

    def test_every_route_has_a_tier(self):
        routes = stability.entries("routes")
        self.assertLessEqual(set(BACKENDS), set(routes))
        for feature in ("eeg.source", "flair.regional", "dwi.mrtrix"):
            self.assertEqual(routes[feature]["tier"], "experimental", feature)

    def test_every_workbench_action_has_a_tier(self):
        source = inspect.getsource(web.handle_action)
        actions = set(re.findall(r'action == "([a-z_]+)"', source))
        listed = {name for name in stability.entries("web") if not name.startswith("GET ")}
        self.assertEqual(actions, listed)

    def test_every_mcp_tool_has_a_tier_and_version(self):
        tools = stability.entries("mcp")
        self.assertEqual(set(McpServer([]).tool_names()), set(tools))
        for name, entry in tools.items():
            self.assertIsInstance(entry.get("version"), int, name)
            self.assertGreaterEqual(entry["version"], 1, name)

    def test_entries_are_complete_and_evidence_paths_exist(self):
        for section in stability.SECTIONS:
            for name, entry in stability.entries(section).items():
                self.assertIn(entry["tier"], stability.TIERS, name)
                self.assertTrue(entry.get("summary") and entry.get("evidence"), f"{section}.{name}")
                for path in re.findall(r"(?:tests|docs|pipelines|examples)/[\w./*-]+\.(?:py|md|toml)", entry["evidence"]):
                    self.assertTrue(list(REPO.glob(path)), f"{section}.{name}: {path} does not exist")

    def test_help_marks_experimental_commands(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.suppress(SystemExit):
            cli.main(["--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("ask [experimental]", text)
        self.assertNotIn("doctor [experimental]", text)
        self.assertIn("docs/STABILITY.md", text)

    def test_stability_doc_is_current(self):
        self.assertEqual((REPO / "docs/STABILITY.md").read_text(encoding="utf-8"), stability.markdown(),
                         "run: PYTHONPATH=src python3 -m unifiedneuroprep.stability --write")


if __name__ == "__main__":
    unittest.main()

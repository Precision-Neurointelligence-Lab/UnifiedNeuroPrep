from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.cli import main
from unifiedneuroprep.workflow import Stage


class AllCommandTest(unittest.TestCase):
    def test_all_runs_inventory_plan_processing_qc_and_package_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eeg = root / "bids/sub-01/eeg"
            eeg.mkdir(parents=True)
            (eeg / "sub-01_task-rest_eeg.edf").touch()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["eeg"]

[execution]
backend = "local"
''')
            for extra, shareable in (([], False), (["--shareable"], True)):
                calls, options = [], []
                with patch("unifiedneuroprep.cli.write_index", side_effect=lambda *a: calls.append("inventory")), \
                     patch("unifiedneuroprep.cli.make_plan", side_effect=lambda *a: (
                         calls.append("plan") or [Stage("eeg", 1, "ready", "", ("tool",))])), \
                     patch("unifiedneuroprep.cli.submit", side_effect=lambda *a: calls.append("run")), \
                     patch("unifiedneuroprep.qc.write_qc", side_effect=lambda *a: (
                         calls.append("qc") or (root / "out/qc_summary.json", {"routes": []}))), \
                     patch("unifiedneuroprep.package.package_project", side_effect=lambda *a, **k: (
                         calls.append("package") or options.append(k) or [root / "out/packages/eeg/Toy_eeg.tar"])):
                    self.assertEqual(main(["all", *extra, str(config)]), 0)
                self.assertEqual(calls, ["inventory", "plan", "run", "qc", "package"])
                self.assertEqual(options, [{"shareable": shareable}])

    def test_all_reports_blocked_route_after_packaging_ready_route(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eeg = root / "bids/sub-01/eeg"
            eeg.mkdir(parents=True)
            (eeg / "sub-01_task-rest_eeg.edf").touch()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["eeg", "smri"]

[execution]
backend = "local"
''')
            stages = [Stage("eeg", 1, "ready", "", ("tool",)),
                      Stage("smri", 1, "blocked", "missing image")]
            with patch("unifiedneuroprep.cli.make_plan", return_value=stages), \
                 patch("unifiedneuroprep.cli.submit") as run, \
                 patch("unifiedneuroprep.qc.write_qc", return_value=(root / "out/qc_summary.json", {"routes": []})), \
                 patch("unifiedneuroprep.package.package_project", return_value=[root / "out/packages/eeg/Toy_eeg.tar"]):
                self.assertEqual(main(["all", str(config)]), 2)
                run.assert_called_once()


if __name__ == "__main__":
    unittest.main()

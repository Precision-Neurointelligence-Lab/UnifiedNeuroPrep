from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep.web import handle_action
from unifiedneuroprep.workflow import Stage


class WebAllTest(unittest.TestCase):
    def test_run_all_collects_qc_and_packages_after_processing_failure(self):
        project = SimpleNamespace(bids=Path("/tmp/bids"), output=Path("/tmp/output"))
        calls = []
        with patch("unifiedneuroprep.web.load_project", return_value=project), \
             patch("unifiedneuroprep.web.load_extensions", return_value={}), \
             patch("unifiedneuroprep.web.discover", return_value=[object()]), \
             patch("unifiedneuroprep.web.make_plan", return_value=[
                 Stage("eeg", 1, "ready", ""), Stage("dwi", 1, "blocked", "missing image")]), \
             patch("unifiedneuroprep.web.write_index", side_effect=lambda *args: calls.append("inventory")), \
             patch("unifiedneuroprep.web.submit", side_effect=lambda *args: (
                 calls.append("run"), (_ for _ in ()).throw(ValueError("eeg failed")))), \
             patch("unifiedneuroprep.web.write_qc", side_effect=lambda *args: (
                 calls.append("qc") or (Path("/tmp/output/qc_summary.json"), {}))), \
             patch("unifiedneuroprep.package.package_project", side_effect=lambda *args: (
                 calls.append("package") or [Path("/tmp/output/packages/eeg.tar")])):
            result = handle_action({"action": "run_all", "project": "study.toml"})
        self.assertEqual(calls, ["inventory", "run", "qc", "package"])
        self.assertEqual(result["attempted"], ["eeg"])
        self.assertEqual(result["blocked"], ["dwi"])
        self.assertEqual(result["errors"], ["eeg failed"])
        self.assertEqual(result["archives"], ["/tmp/output/packages/eeg.tar"])


if __name__ == "__main__":
    unittest.main()

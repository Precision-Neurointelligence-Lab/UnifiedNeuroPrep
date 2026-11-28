import json
from pathlib import Path
import tarfile
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

from unifiedneuroprep.cli import main
from unifiedneuroprep.jobs import _lock_available, job_status, start_job
from unifiedneuroprep.package import package_project
from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import write_qc
from unifiedneuroprep.reviews import record_ai_review, record_human_review
from unifiedneuroprep.web import create_project


class BackgroundJobTest(unittest.TestCase):
    def test_job_returns_immediately_blocks_duplicates_and_preserves_result(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = SimpleNamespace(output=Path(temporary))
            release = threading.Event()
            started = threading.Event()

            def run(update):
                update("processing", "eeg", "running")
                started.set()
                self.assertTrue(release.wait(2))
                update("processing", "eeg", "complete")
                return {"attempted": ["eeg"], "errors": [], "archives": []}

            first = start_job(project, ["eeg"], run)
            self.assertEqual(first["status"], "running")
            self.assertTrue(started.wait(2))
            self.assertFalse(_lock_available(project.output / ".unifiedneuroprep/active_job.json"))
            with self.assertRaisesRegex(ValueError, "already running"):
                start_job(project, ["eeg"], run)
            release.set()
            for _ in range(100):
                result = job_status(project)
                if result["status"] == "completed":
                    break
                time.sleep(.01)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["stages"]["eeg"]["status"], "complete")
            self.assertEqual(result["result"]["attempted"], ["eeg"])
            self.assertEqual(json.loads((project.output / ".unifiedneuroprep/active_job.json").read_text())["status"],
                             "completed")

    def test_reopened_workbench_marks_stale_running_job_interrupted(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = SimpleNamespace(output=Path(temporary))
            path = project.output / ".unifiedneuroprep/active_job.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"id": "old", "instance": "stopped-server", "status": "running",
                                        "phase": "processing", "started_at": "2026-01-01T00:00:00+00:00",
                                        "attempted": ["eeg"], "stages": {}}))
            result = job_status(project)
            self.assertEqual(result["status"], "interrupted")
            self.assertIn("Inspect outputs and logs", result["error"])


class ReviewAndProvenanceTest(unittest.TestCase):
    def test_cli_can_record_a_researcher_decision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bids").mkdir()
            config = root / "project.toml"
            create_project({"project": str(config), "bids": str(root / "bids"),
                            "output": str(root / "out"), "name": "Study", "modalities": ["flair"]})
            self.assertEqual(main(["review", str(config), "--modality", "flair", "--target", "sub-01",
                                   "--decision", "exclude", "--note", "Mask failed review"]), 0)
            events = json.loads((root / "out/qc_reviews.json").read_text())["events"]
            self.assertEqual(events[0]["decision"], "exclude")

    def test_ai_evidence_human_decision_and_provenance_survive_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bids").mkdir()
            config = root / "project.toml"
            create_project({"project": str(config), "bids": str(root / "bids"),
                            "output": str(root / "out"), "name": "Study", "modalities": ["flair"]})
            project = load_project(config)
            figure = project.output / "flair/qc/figure.png"
            figure.parent.mkdir(parents=True)
            figure.write_bytes(b"figure")
            description = project.output / "flair/derivatives/dataset_description.json"
            description.parent.mkdir(parents=True)
            description.write_text(json.dumps({"Name": "Example", "DatasetType": "derivative",
                                               "GeneratedBy": [{"Name": "Example Tool", "Version": "1"}]}))
            write_qc(project)
            ai = record_ai_review(project, "ollama", "test-model", "Check alignment.",
                                  ["flair/qc/figure.png"])
            human = record_human_review(project, "flair", "sub-01", "rerun", "Inspect mask edge.",
                                        ["flair/qc/figure.png"], ai["id"])
            self.assertEqual(human["ai_review_id"], ai["id"])
            self.assertIn("qc_summary.json", human["evidence"])
            with self.assertRaisesRegex(ValueError, "not part of"):
                record_human_review(project, "flair", "all", "accept", "", [], "unknown")
            _, summary = write_qc(project)
            self.assertEqual(summary["routes"][0]["latest_decisions"], {"sub-01": "rerun"})
            archive, = package_project(project)
            with tarfile.open(archive) as bundle:
                names = set(bundle.getnames())
                provenance = json.load(bundle.extractfile("provenance.json"))
            self.assertIn("qc_reviews.json", names)
            self.assertTrue(provenance["derivative_descriptions"]["flair"][0]["generated_by_valid"])
            self.assertEqual(provenance["pipeline"]["name"], "UnifiedNeuroPrep")
            self.assertIsNone(provenance["software"]["container_images"]["fmriprep"]["immutable_digest"])


if __name__ == "__main__":
    unittest.main()

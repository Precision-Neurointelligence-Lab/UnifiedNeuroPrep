"""EEG output metadata remains usable for empty tables and session reruns."""
from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep.package import package_project


SCRIPT = Path(__file__).resolve().parents[1] / "pipelines/eeg/generic/preprocess.py"
SPEC = importlib.util.spec_from_file_location("generic_eeg_preprocess", SCRIPT)
assert SPEC and SPEC.loader
eeg = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(eeg)


class EEGMetadataTests(unittest.TestCase):
    def test_session_mode_and_empty_index_survive_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            recording = root / "bids/sub-01/ses-02/eeg/sub-01_ses-02_task-rest_eeg.edf"
            recording.parent.mkdir(parents=True)
            recording.touch()
            output = root / "output/eeg"
            with patch.object(sys, "argv", [str(SCRIPT), "--bids", str(root / "bids"),
                                             "--output", str(output)]), \
                 patch.object(eeg, "process", return_value=[]):
                self.assertEqual(eeg.main(), 0)
            with (output / "index.csv").open(newline="") as stream:
                reader = csv.DictReader(stream)
                self.assertIn("session_id", reader.fieldnames)
                self.assertEqual(list(reader), [])
            self.assertEqual(json.loads((output / "eeg_settings.json").read_text())["unit"], "session")
            archive, = package_project(SimpleNamespace(name="Example", output=root / "output",
                                                       modalities=("eeg",)))
            with tarfile.open(archive) as bundle:
                self.assertIn("eeg/eeg_settings.json", bundle.getnames())

    def test_changed_condition_excludes_old_output_from_package_and_qc(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            eeg_root = output / "eeg"
            active = eeg_root / "sub-01/ses-01/sub-01_ses-01_task-rest_eeg/rest"
            stale = active.parent / "EO"
            for folder in (active, stale):
                folder.mkdir(parents=True)
                (folder / "recording_summary.json").write_text('{"status":"success"}')
                (folder / "artifact_qc.json").write_text('{"bad_channels":[]}')
                (folder / "channel_power_features.csv").write_text("channel,alpha_power\nCz,1\n")
            (active / "recording_summary.json").write_text(
                '{"status":"success","source":{"undefined_envelope_edges":{"alpha":2}}}')
            (eeg_root / "index.csv").write_text(
                "subject,session,session_id,recording,condition,status\n"
                "sub-01,ses-01,sub-01_ses-01,sub-01_ses-01_task-rest_eeg,rest,success\n")
            archive, = package_project(SimpleNamespace(name="Example", output=output,
                                                       modalities=("eeg",)))
            with tarfile.open(archive) as bundle:
                names = bundle.getnames()
            self.assertTrue(any("/rest/" in name for name in names))
            self.assertFalse(any("/EO/" in name for name in names))
            self.assertNotIn("/EO/", (eeg_root / "products.csv").read_text())
            qc = json.loads((output / "qc_summary.json").read_text())
            self.assertEqual(len(qc["routes"][0]["eeg_artifact_qc"]), 1)
            self.assertEqual(qc["routes"][0]["eeg_source_review"][0]["undefined_edges"]["alpha"], 2)


class EEGArrayModesTests(unittest.TestCase):
    """--participants (one Slurm array task) plus --collect write the same route outputs as one whole-route run."""

    @staticmethod
    def _fake_process(path, bids, output, config):
        relative = path.relative_to(bids)
        if relative.parts[0] == "sub-03":
            raise ValueError("unreadable header")
        session = relative.parts[1] if relative.parts[1].startswith("ses-") else ""
        return [{"subject": relative.parts[0], "session": session,
                 "session_id": f"{relative.parts[0]}_{session}" if session else "", "recording": path.stem,
                 "condition": condition, "status": "success", "duration_sec": 61.5, "n_channels": 32,
                 "amplitude_qc_channels": ["Fp1"], "provenance": {"large": True}}
                for condition in ("eyes_open", "eyes_closed")]

    def _run(self, bids, output, *extra):
        argv = [str(SCRIPT), "--bids", str(bids), "--output", str(output), *extra]
        with patch.object(sys, "argv", argv), patch.object(eeg, "process", side_effect=self._fake_process), \
             patch.object(eeg, "_packages", return_value={"mne": "1.0"}):
            return eeg.main()

    def test_participants_then_collect_equal_one_whole_route_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for subject in ("sub-01", "sub-02", "sub-03"):
                for session in ("ses-1", "ses-2"):
                    path = root / f"bids/{subject}/{session}/eeg/{subject}_{session}_task-rest_eeg.edf"
                    path.parent.mkdir(parents=True)
                    path.touch()
            whole, parts = root / "whole/eeg", root / "parts/eeg"
            self.assertEqual(self._run(root / "bids", whole), 1)  # sub-03 fails
            self.assertEqual(self._run(root / "bids", parts, "--participants", "sub-02,sub-01"), 0)
            self.assertFalse((parts / "index.csv").exists())  # tasks never write the route index
            self.assertEqual(self._run(root / "bids", parts, "--participants", "sub-03"), 1)
            self.assertEqual(self._run(root / "bids", parts, "--collect"), 1)
            for name in ("index.csv", "eeg_settings.json", "processing_manifest.json"):
                self.assertEqual((whole / name).read_text(), (parts / name).read_text(), name)
            data = json.loads((parts / eeg.UNITS_FOLDER / "sub-01.json").read_text())
            self.assertNotIn("provenance", data["recordings"]["sub-01/ses-1/eeg/sub-01_ses-1_task-rest_eeg.edf"][0])

    def test_collect_keeps_rows_of_subjects_finished_by_an_earlier_whole_route_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for subject in ("sub-01", "sub-02"):
                path = root / f"bids/{subject}/eeg/{subject}_task-rest_eeg.edf"
                path.parent.mkdir(parents=True)
                path.touch()
            whole, output = root / "whole/eeg", root / "out/eeg"
            self._run(root / "bids", whole)
            self._run(root / "bids", output)  # earlier whole-route run, then one subject again as a task
            self._run(root / "bids", output, "--participants", "sub-02")
            self.assertEqual(self._run(root / "bids", output, "--collect"), 0)
            for name in ("index.csv", "eeg_settings.json", "processing_manifest.json"):
                self.assertEqual((whole / name).read_text(), (output / name).read_text(), name)

    def test_collect_marks_subjects_without_results_failed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for subject in ("sub-01", "sub-02"):
                path = root / f"bids/{subject}/eeg/{subject}_task-rest_eeg.edf"
                path.parent.mkdir(parents=True)
                path.touch()
            output = root / "out/eeg"
            self._run(root / "bids", output, "--participants", "sub-01")
            self.assertEqual(self._run(root / "bids", output, "--collect"), 1)
            with (output / "index.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([(row["subject"], row["status"]) for row in rows],
                             [("sub-01", "success"), ("sub-01", "success"), ("sub-02", "failed")])
            self.assertIn("no EEG task result", rows[-1]["error"])
            # Results made with other [eeg] settings are not used.
            self.assertEqual(self._run(root / "bids", output, "--collect", "--no-ica"), 1)
            with (output / "index.csv").open(newline="") as stream:
                self.assertTrue(all(row["status"] == "failed" for row in csv.DictReader(stream)))


if __name__ == "__main__":
    unittest.main()

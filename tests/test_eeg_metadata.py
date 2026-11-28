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


if __name__ == "__main__":
    unittest.main()

"""The optional WMH regional route must configure one visit without a scheduler."""
from __future__ import annotations

import os
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.inventory import Session
from unifiedneuroprep.local import _run_flair_regional, requirements
from unifiedneuroprep.project import load_project


ROOT = Path(__file__).resolve().parents[1]


class FlairLocalTest(unittest.TestCase):
    def test_regional_stage_is_wired_and_resumes_existing_products(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            anat = root / "bids/sub-01/anat"
            anat.mkdir(parents=True)
            t1, flair = anat / "sub-01_T1w.nii.gz", anat / "sub-01_FLAIR.nii.gz"
            t1.write_bytes(b"t1")
            flair.write_bytes(b"flair")
            license_file = root / "license.txt"
            license_file.write_text("test")
            config = root / "project.toml"
            config.write_text('''[project]
name = "Study"
bids = "bids"
output = "out"
modalities = ["flair"]
[images]
lstai = "lstai:test"
flair_regional = "regional:test"
[tools]
fs_license = "license.txt"
[flair]
regional = true
''')
            project = load_project(config)
            output = project.output / "flair"
            target = output / "derivatives/sub-01"
            target.mkdir(parents=True)
            for name in ("wmh_mask.nii.gz", "wmh_prob.nii.gz"):
                (target / name).write_bytes(b"map")
            calls = []
            def fake_run(command, log, record, detail):
                calls.append(command)
                # the visit runs a private copy of the shell steps, not the repository's live files
                launcher = Path(next(item for item in command if item.endswith("run_regional.sh")))
                self.assertNotEqual(launcher.resolve(), (ROOT / "pipelines/flair/generic/run_regional.sh").resolve())
                self.assertTrue(launcher.is_relative_to(output / "work"))
                copies = [(launcher, ROOT / "pipelines/flair/generic/run_regional.sh")] + [
                    (launcher.parents[1] / "01_wmh" / name, ROOT / "pipelines/flair/01_wmh" / name)
                    for name in ("session_env.sh", "freesurfer.sh", "regional_stats.sh", "qc_session.sh",
                                 "bullseye_wmh.py", "mni_lobar_wmh.py")]
                for copy, live in copies:
                    self.assertEqual(copy.read_bytes(), live.read_bytes())
                    self.assertEqual(copy.stat().st_mtime_ns, live.stat().st_mtime_ns)
                launchers.append(launcher)
                for name in ("wmh_summary.csv", "wmh_bullseye_stats.csv", "wmh_jhu_stats.csv",
                             "wmh_mni_lobar_stats.csv"):
                    file = target / "regional_stats" / name
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text("header\n")
                qc = target / "qc/qc_metrics.json"
                qc.parent.mkdir(parents=True, exist_ok=True)
                qc.write_text("{}")
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            row = Session("sub-01", "", True, False, False, False, True)
            launchers = []
            with patch("unifiedneuroprep.local.runtime", return_value="docker"), \
                 patch("unifiedneuroprep.local._run", side_effect=fake_run):
                _run_flair_regional(project, row, output, t1, flair, target, 2, 8192)
                _run_flair_regional(project, row, output, t1, flair, target, 2, 8192)
            self.assertEqual(len(calls), 1)
            self.assertFalse(launchers[0].parents[1].exists())   # the private copy is removed afterwards
            self.assertTrue(any("run_regional.sh" in item for item in calls[0]))

    def test_regional_request_names_its_missing_tool_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Study"
bids = "bids"
output = "out"
modalities = ["flair"]
[images]
lstai = "lstai:test"
[flair]
regional = true
''')
            missing, _ = requirements(load_project(config), "flair")
            self.assertTrue(any("[images].flair_regional" in item for item in missing))
            self.assertTrue(any("[tools].fs_license" in item for item in missing))

    def test_session_environment_accepts_a_sessionless_visit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t1, flair = root / "t1.nii.gz", root / "flair.nii.gz"
            t1.write_bytes(b"t1")
            flair.write_bytes(b"flair")
            env = os.environ.copy()
            env.update({"UNP_STUDY": "Study", "UNP_TAG": "sub-01", "UNP_SESSION": "",
                        "UNP_T1": str(t1), "UNP_FLAIR": str(flair),
                        "UNP_BASE": str(root / "derivatives/sub-01"),
                        "UNP_WORK": str(root / "work"), "UNP_RUN": str(root)})
            source = ROOT / "pipelines/flair/01_wmh/session_env.sh"
            result = subprocess.run(["bash", "-c",
                                     'source "$1"; load_manifest_input; printf "%s|%s|%s" "$SUBJ" "$SITE" "$SESSION"',
                                     "bash", str(source)], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, "sub-01|Study|")


if __name__ == "__main__":
    unittest.main()

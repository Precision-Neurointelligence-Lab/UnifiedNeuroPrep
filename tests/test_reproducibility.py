"""Container digests, privacy of the provenance record and the reproducibility level."""
import getpass
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from unifiedneuroprep import reproducibility as rep
from unifiedneuroprep.package import package_project
from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import write_qc
from unifiedneuroprep.reviews import record_human_review

LICENSE_TEXT = "secret-license-line someone@example.org"


def _section(**changes):
    """A minimal level-4 sMRI section; tests remove one piece at a time."""
    section = {
        "modality": "smri", "known_route": True,
        "images": [{"role": "fmriprep", "reference": "fmriprep-25.1.3.sif", "version_hint": "25.1.3",
                    "runtime": "apptainer", "pinned": True, "file_present": True, "sha256": "a" * 64}],
        "images_in_records_not_configured": [],
        "patches": [{"tool": "fMRIPrep", "name": "p.py", "sha256": "b" * 64}],
        "runs": {"records": 2, "complete": 2, "primary_complete": 1, "primary_without_inputs": 0,
                 "primary_without_command": 0, "commanded_without_inputs": 0},
        "reproduced": None,
    }
    section.update(changes)
    return section


ENV = {"unifiedneuroprep": {"code": {"source_sha256": "c" * 64}},
       "container_runtime": {"versions": {"apptainer": "apptainer version 1.3.0"}}}


class LevelTests(unittest.TestCase):
    def test_levels_from_recorded_facts(self):
        self.assertEqual(rep.assess(_section(), ENV)["level"], 4)
        self.assertEqual(rep.assess(_section(runs={"records": 0}), ENV)["level"], 0)
        unversioned = _section(images=[{**_section()["images"][0], "version_hint": None, "pinned": False}])
        self.assertEqual(rep.assess(unversioned, ENV)["level"], 1)
        no_runtime = rep.assess(_section(), {**ENV, "container_runtime": {"versions": {}}})
        self.assertEqual(no_runtime["level"], 1)
        self.assertIn("apptainer version unavailable", no_runtime["missing_for_next"][0])
        tag = _section(images=[{"role": "fmriprep", "reference": "nipreps/fmriprep:25.1.3", "runtime": "docker",
                                "version_hint": "25.1.3", "pinned": False}])
        result = rep.assess(tag, {**ENV, "container_runtime": {"versions": {"docker": "Docker 27"}}})
        self.assertEqual((result["level"], result["label"]), (2, "versioned"))
        self.assertIn("pin fmriprep", result["missing_for_next"][0])
        unhashed = rep.assess(_section(patches=[{"name": "p.py", "sha256": None}]), ENV)
        self.assertEqual(unhashed["level"], 2)
        stale = rep.assess(_section(images_in_records_not_configured=["fmriprep-24.0.0.sif"]), ENV)
        self.assertEqual(stale["level"], 2)
        no_command = _section(runs={**_section()["runs"], "primary_without_command": 1})
        self.assertEqual(rep.assess(no_command, ENV)["level"], 3)
        self.assertIn("without the exact command", rep.assess(no_command, ENV)["missing_for_next"][0])
        four = rep.assess(_section(), ENV)
        self.assertIn("--target reproduced --decision accept", four["missing_for_next"][0])
        five = rep.assess(_section(reproduced={"decision": "accept"}), ENV)
        self.assertEqual((five["level"], five["label"], five["missing_for_next"]), (5, "reproduced", []))
        self.assertEqual(rep.assess(_section(reproduced={"decision": "rerun"}), ENV)["level"], 4)
        python_eeg = _section(modality="eeg", images=[], patches=[])
        self.assertEqual(rep.assess(python_eeg, ENV)["level"], 2)

    def test_console_line_is_one_line(self):
        line = rep.reproducibility_line("fmri", rep.assess(_section(modality="fmri"), ENV))
        self.assertTrue(line.startswith("fmri   reproducibility 4/5 rerunnable; next: "))
        self.assertNotIn("\n", line)


class DigestTests(unittest.TestCase):
    def test_image_hash_is_cached_by_path_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            image = root / "images" / "tool-1.2.3.sif"
            image.parent.mkdir()
            image.write_bytes(b"fake image " * 1000)
            cache = root / "out" / "metadata"
            real = rep.sha256_file
            with patch.object(rep, "sha256_file", side_effect=real) as hashed:
                first = rep.image_file_sha256(image, cache)
                second = rep.image_file_sha256(image, cache)
                self.assertEqual(first, second)
                self.assertEqual(hashed.call_count, 1)
                text = (cache / rep.DIGEST_CACHE).read_text()
                self.assertIn(first, text)
                self.assertNotIn(str(image.parent), text)  # keyed by a hash of the path, not the path
                image.write_bytes(b"rebuilt image")
                third = rep.image_file_sha256(image, cache)
                self.assertEqual(hashed.call_count, 2)
                self.assertNotEqual(third, first)

    def test_docker_inspect_digest_or_quiet_skip(self):
        payload = json.dumps({"Id": "sha256:" + "d" * 64, "RepoDigests": ["nipreps/fmriprep@sha256:" + "e" * 64]})
        done = subprocess.CompletedProcess([], 0, stdout=payload + "\n", stderr="")
        with patch.object(rep.shutil, "which", return_value="/usr/bin/docker"), \
             patch.object(rep.subprocess, "run", return_value=done) as run:
            identity = rep.docker_image_identity("nipreps/fmriprep:25.1.3")
        self.assertEqual(run.call_args[0][0][1:3], ["image", "inspect"])
        self.assertEqual(identity["image_id"], "sha256:" + "d" * 64)
        self.assertEqual(len(identity["repo_digests"]), 1)
        missing = subprocess.CompletedProcess([], 1, stdout="", stderr="No such image")
        with patch.object(rep.shutil, "which", return_value="/usr/bin/docker"), \
             patch.object(rep.subprocess, "run", return_value=missing):
            self.assertEqual(rep.docker_image_identity("unknown:1"), {})
        with patch.object(rep.shutil, "which", return_value=None):
            self.assertEqual(rep.docker_image_identity("nipreps/fmriprep:25.1.3"), {})


class PrivacyAndPackageTests(unittest.TestCase):
    def test_scrub_removes_home_user_and_host(self):
        with patch.object(rep.getpass, "getuser", return_value="jdoe"), \
             patch.object(rep.socket, "gethostname", return_value="node17.cluster.example"), \
             patch.dict(os.environ, {"HOME": "/home/jdoe"}):
            cleaned = rep.scrub({"a": "/home/jdoe/x.sif on node17 by jdoe", "b": ["node17.cluster.example"],
                                 "c": "jdoeX keeps a longer word"})
        self.assertEqual(cleaned["a"], "~/x.sif on <host> by <user>")
        self.assertEqual(cleaned["b"], ["<host>"])
        self.assertEqual(cleaned["c"], "jdoeX keeps a longer word")

    def test_package_records_pinned_environment_without_private_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home" / "researcher"
            (home / "bids").mkdir(parents=True)
            image = home / "images" / "fmriprep-25.1.3.sif"
            image.parent.mkdir()
            image.write_bytes(b"fake fmriprep image")
            license_file = home / "license.txt"
            license_file.write_text(LICENSE_TEXT)
            config = home / "project.toml"
            config.write_text(f'''[project]
name = "Study"
bids = "bids"
output = "out"
modalities = ["smri"]
[images]
fmriprep = "{image}"
[tools]
fs_license = "{license_file}"
[execution]
fmriprep_args = ["--bids-filter-file", "{home}/filter.json"]
''')
            project = load_project(config)
            record = project.output / "smri" / "qc" / "sub-01_smri.json"
            record.parent.mkdir(parents=True)
            record.write_text(json.dumps({
                "modality": "smri", "participant": "sub-01", "status": "complete",
                "command": ["apptainer", "run", "--bind", f"{home}/bids:/data:ro", str(image.resolve()),
                            "/data", "/out", "participant"],
                "inputs": [[str(home / "bids/sub-01/anat/sub-01_T1w.nii.gz"), 10, 1], ["image", str(image)]],
                "fmriprep_patches": [{"file": f"{home}/repo/patches/smriprep_fix.py", "target": "/opt/x.py",
                                      "purpose": "thread count", "sha256": "f" * 64}],
                "started_at": "2026-01-01T10:00:00+00:00", "finished_at": "2026-01-01T12:00:00+00:00"}))
            versions = {"apptainer": "apptainer version 1.3.0"}
            with patch.dict(os.environ, {"HOME": str(home)}), \
                 patch.object(rep, "runtime_versions", return_value=versions):
                output = io.StringIO()
                with redirect_stdout(output):
                    archive, = package_project(project)
                self.assertIn("smri   reproducibility 4/5 rerunnable", output.getvalue())
                manifest_file = project.output / "packages/smri/manifest.json"
                manifest = json.loads(manifest_file.read_text())
                if os.environ.get("SHOW_MANIFEST"):
                    print(json.dumps(manifest, indent=1)[:3500])
                with tarfile.open(archive) as bundle:
                    provenance_text = bundle.extractfile("provenance.json").read().decode()
                    qc = json.load(bundle.extractfile("qc_summary.json"))
                self.assertEqual(manifest["reproducibility"]["level"], 4)
                self.assertEqual(qc["routes"][0]["reproducibility"]["level"], 4)
                section = manifest["provenance"]
                fmriprep = section["images"][0]
                self.assertEqual(fmriprep["reference"], "fmriprep-25.1.3.sif")
                self.assertEqual(fmriprep["sha256"], rep.sha256_file(image))
                self.assertEqual(fmriprep["runtime"], "apptainer")
                self.assertEqual(section["patches"][0]["name"], "smriprep_fix.py")
                self.assertEqual(section["runs"]["time_range"]["last_finished"], "2026-01-01T12:00:00+00:00")
                self.assertEqual(section["settings"]["fmriprep_args"], ["--bids-filter-file", "filter.json"])
                self.assertEqual(section["environment"]["freesurfer_license"], "present")
                self.assertIn("source_sha256", section["environment"]["unifiedneuroprep"]["code"])
                self.assertIn("smri", json.loads(provenance_text)["modalities"])
                for text in (provenance_text, manifest_file.read_text()):
                    self.assertNotIn(str(home), text)
                    self.assertNotIn(temporary, text)  # no absolute path at all, not only the home folder
                    self.assertNotIn(LICENSE_TEXT, text)
                    self.assertNotIn("someone@example.org", text)
                    self.assertNotIn(socket.gethostname(), text)
                    user = getpass.getuser()
                    if len(user) >= 3:
                        self.assertNotRegex(text, rf"(?<![A-Za-z0-9]){user}(?![A-Za-z0-9])")
                # A researcher records a matching rerun with the existing review mechanism.
                record_human_review(project, "smri", rep.REPRODUCED_TARGET, "accept",
                                    "rerun matched all feature tables", [])
                _, summary = write_qc(project)
                self.assertEqual(summary["routes"][0]["reproducibility"]["level"], 5)


if __name__ == "__main__":
    unittest.main()

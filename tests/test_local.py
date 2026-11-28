from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.cli import main
from unifiedneuroprep.inventory import Session, discover
from unifiedneuroprep.local import (_container_command, _native_products, _run,
                                    _subject_fingerprint, eeg_engine,
                                    freesurfer_work_path_issues, requirements,
                                    work_directory)
from unifiedneuroprep.project import load_project
from unifiedneuroprep.workflow import Stage, make_plan, submit


class LocalExecutionTest(unittest.TestCase):
    def test_confirmed_freesurfer_long_path_selects_short_work_automatically(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Study"
bids = "bids"
output = "out"
modalities = ["smri", "fmri"]
''')
            project = load_project(config)
            rows = [Session("sub-01", "ses-1", True, True, False, False, False)]
            long_output = replace(project, output=Path("/tmp") / ("nested-work-" * 10))
            with patch("unifiedneuroprep.local.tempfile.gettempdir", return_value="/tmp"), \
                 patch("unifiedneuroprep.local.shutil.disk_usage",
                       return_value=SimpleNamespace(free=100 * 1024**3)):
                for modality in ("smri", "fmri"):
                    work, issue = work_directory(long_output, modality, rows)
                    self.assertIsNone(issue)
                    self.assertTrue(str(work).startswith("/tmp/unp-"))
                    self.assertEqual(freesurfer_work_path_issues(long_output, modality, rows), [])
                with patch("unifiedneuroprep.local.shutil.disk_usage",
                           return_value=SimpleNamespace(free=1024**3)):
                    _, issue = work_directory(long_output, "smri", rows)
                    self.assertIn("less than 16 GiB", issue)
            explicit_long = replace(project, work_dir=Path("/tmp") / ("nested-work-" * 10))
            for modality in ("smri", "fmri"):
                issues = freesurfer_work_path_issues(explicit_long, modality, rows)
                self.assertIn("mris_expand", " ".join(issues))
                self.assertIn("[execution].work_dir", " ".join(issues))
            short_work = replace(long_output, work_dir=Path("/tmp/unp"))
            self.assertEqual(freesurfer_work_path_issues(short_work, "smri", rows), [])
            self.assertEqual(freesurfer_work_path_issues(short_work, "dwi", rows), [])

    def test_dwi_resolution_and_short_work_directory_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Study"
bids = "bids"
output = "out"
modalities = ["dwi"]

[execution]
work_dir = "short-work"

[dwi]
output_resolution = 1.5
''')
            project = load_project(config)
            self.assertEqual(project.work_dir, root / "short-work")
            self.assertEqual(project.dwi_output_resolution, 1.5)
            config.write_text(config.read_text().replace("output_resolution = 1.5",
                                                        "output_resolution = 0"))
            with self.assertRaisesRegex(ValueError, "dwi.output_resolution"):
                load_project(config)

    def test_changed_bids_sidecar_invalidates_native_stage_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            func = root / "bids/sub-01/func"
            func.mkdir(parents=True)
            sidecar = func / "sub-01_task-rest_bold.json"
            sidecar.write_text('{"RepetitionTime": 2}')
            config = root / "project.toml"
            config.write_text('''[project]
name = "Study"
bids = "bids"
output = "out"
modalities = ["fmri"]
''')
            project = load_project(config)
            first = _subject_fingerprint(project, "sub-01", "fmri", ("",), "image:1")
            sidecar.write_text('{"RepetitionTime": 3}')
            second = _subject_fingerprint(project, "sub-01", "fmri", ("",), "image:1")
            self.assertNotEqual(first, second)

    def test_native_completion_requires_products_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            derivatives = Path(tmp)
            folder = derivatives / "sub-01/func"
            folder.mkdir(parents=True)
            (folder / "sub-01_task-rest_space-MNI_desc-preproc_bold.nii.gz").touch()
            self.assertIn("sub-01: confounds", _native_products("fmri", derivatives, "sub-01", "rest"))
            self.assertIn("native HTML report", _native_products("fmri", derivatives, "sub-01", "rest"))
            (folder / "sub-01_task-rest_desc-confounds_timeseries.tsv").touch()
            (derivatives / "sub-01.html").touch()
            self.assertEqual(_native_products("fmri", derivatives, "sub-01", "rest"), [])
            self.assertIn("ses-2: preprocessed BOLD", _native_products(
                "fmri", derivatives, "sub-01", "rest", ("ses-2",)))

    def test_success_exit_with_new_nipype_crash_is_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            crash = root / "derivatives/sub-01/log/crash-node.txt"
            def write_crash(*args, **kwargs):
                crash.parent.mkdir(parents=True)
                crash.write_text("Node: registration\n")
                return subprocess.CompletedProcess(args[0], 0)
            status = root / "qc/status.json"
            status.parent.mkdir()
            with patch("unifiedneuroprep.local.subprocess.run", side_effect=write_crash):
                with self.assertRaisesRegex(RuntimeError, "crash file"):
                    _run(["tool"], root / "logs/run.log", status,
                         {"modality": "fmri", "participant": "sub-01"}, root / "derivatives")
            result = json.loads(status.read_text())
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["crash_files"], [str(crash)])

    def test_eeg_docker_environment_prepares_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            bids.mkdir()
            fake_bin = root / "bin"
            fake_bin.mkdir()
            docker = fake_bin / "docker"
            calls = root / "calls.txt"
            docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_CALLS"\n'
                              'if [ "$1 $2" = "image inspect" ]; then exit 1; fi\n')
            docker.chmod(0o755)
            env = dict(os.environ, PATH=str(fake_bin) + os.pathsep + os.environ["PATH"],
                       DOCKER_CALLS=str(calls), EEG_RUNTIME="docker", EEG_IMAGE="unifiedneuroprep:0.1")
            script = Path(__file__).resolve().parents[1] / "pipelines/eeg/generic/run_local.sh"
            subprocess.run(["bash", str(script), str(bids), str(root / "out"), "Toy"],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            self.assertEqual([line.split()[0:2] for line in calls.read_text().splitlines()],
                             [["image", "inspect"], ["build", "-f"], ["run", "--rm"]])

    def test_ready_eeg_runs_even_when_smri_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            anat = root / "bids/sub-01/anat"
            eeg = root / "bids/sub-01/eeg"
            anat.mkdir(parents=True)
            eeg.mkdir()
            (anat / "sub-01_T1w.nii.gz").touch()
            (eeg / "sub-01_task-rest_eeg.edf").touch()
            config = root / "project.toml"
            config.write_text(f'''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["smri", "eeg"]

[eeg]
runtime = "python"
python = "{sys.executable}"
''')
            project = load_project(config)
            with patch("unifiedneuroprep.local.resources", return_value=(2, 4096)):
                stages = make_plan(project, discover(project.bids), Path(__file__).resolve().parents[1])
                self.assertEqual([stage.status for stage in stages], ["blocked", "ready"])
                with patch("unifiedneuroprep.workflow.subprocess.run") as execute:
                    self.assertEqual(main(["run", str(config)]), 2)
                    execute.assert_called_once()
                    self.assertTrue((root / "out/metadata/sessions.csv").is_file())

    def test_container_command_limits_and_mounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            out = root / "out"
            license_file = root / "license.txt"
            for path in (bids, out):
                path.mkdir()
            license_file.touch()
            command = _container_command("docker", "tool:v1", bids, out, license_file,
                                         ["--version"], threads=2, memory_mb=8192)
            self.assertEqual(command[:3], ["docker", "run", "--rm"])
            self.assertIn("--cpus", command)
            self.assertIn("8192m", command)
            self.assertIn(f"type=bind,src={bids},dst={bids},readonly", command)
            self.assertIn(f"type=bind,src={license_file},dst={license_file},readonly", command)

    def test_incompatible_image_and_missing_license_have_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            bids.mkdir()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["smri"]

[execution]
container_runtime = "docker"

[images]
fmriprep = "missing.sif"
''')
            project = load_project(config)
            with patch("unifiedneuroprep.local.resources", return_value=(2, 12288)), \
                 patch("unifiedneuroprep.local.shutil.which", return_value="/usr/bin/docker"):
                missing, detail = requirements(project, "smri")
            self.assertTrue(any("image file" in item for item in missing))
            self.assertIn("[tools].fs_license", missing)
            self.assertIn("2 CPU", detail)

    def test_dwi_plan_names_missing_gradient_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            anat = root / "bids/sub-01/dwi"
            anat.mkdir(parents=True)
            (root / "bids/sub-01/anat").mkdir()
            (root / "bids/sub-01/anat/sub-01_T1w.nii.gz").touch()
            (anat / "sub-01_dwi.nii.gz").touch()
            (anat / "sub-01_dwi.bval").touch()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["dwi"]
''')
            project = load_project(config)
            plan = make_plan(project, discover(project.bids), Path(__file__).resolve().parents[1])
            self.assertEqual(plan[0].status, "blocked")
            self.assertIn("sub-01_dwi.bvec", plan[0].reason)

    def test_eeg_auto_selects_apptainer_for_sif(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            image = root / "eeg.sif"
            image.touch()
            config = root / "project.toml"
            config.write_text(f'''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["eeg"]

[eeg]
runtime = "auto"
image = "{image}"
''')
            project = load_project(config)
            with patch("unifiedneuroprep.local.shutil.which", return_value="/usr/bin/apptainer"), \
                 patch("unifiedneuroprep.local.resources", return_value=(2, 4096)):
                self.assertEqual(eeg_engine(project), "apptainer")
                self.assertEqual(requirements(project, "eeg")[0], [])

    def test_failure_in_one_stage_does_not_skip_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["eeg"]
''')
            project = load_project(config)
            stages = [Stage("first", 1, "ready", "", ("false",)),
                      Stage("second", 1, "ready", "", ("true",))]
            with patch("unifiedneuroprep.workflow.subprocess.run",
                       side_effect=[subprocess.CalledProcessError(1, "false"), None]) as execute:
                with self.assertRaisesRegex(ValueError, "first"):
                    submit(project, stages)
            self.assertEqual(execute.call_count, 2)


if __name__ == "__main__":
    unittest.main()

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
from unifiedneuroprep.local import (_container_command, _native_products, _qsirecon_args, _run,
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

    def test_fmriprep_25_1_3_patches_are_mounted_and_can_be_disabled(self):
        from unifiedneuroprep.fmriprep_patches import fmriprep_patches, image_version
        self.assertEqual(image_version("nipreps/fmriprep:25.1.3"), "25.1.3")
        self.assertEqual(image_version("/images/fmriprep-25.1.3.simg"), "25.1.3")
        self.assertIsNone(image_version("nipreps/fmriprep:latest"))
        fmri = fmriprep_patches("nipreps/fmriprep:25.1.3", "fmri")
        smri = fmriprep_patches("nipreps/fmriprep:25.1.3", "smri")
        self.assertEqual(len(fmri), 3)
        self.assertEqual(len(smri), 2)  # the field-map mask fix is fMRI only
        self.assertTrue(all(Path(item["file"]).is_file() and len(item["sha256"]) == 64 for item in fmri))
        self.assertEqual(fmriprep_patches("nipreps/fmriprep:25.1.3", "fmri", enabled=False), [])
        self.assertEqual(fmriprep_patches("nipreps/fmriprep:23.2.0", "fmri"), [])
        self.assertEqual(fmriprep_patches("nipreps/fmriprep:25.1.3", "dwi"), [])
        mounts = tuple((item["file"], item["target"]) for item in fmri)
        apptainer = _container_command("apptainer", "fmriprep.sif", Path("/b"), Path("/o"), None, ["x"],
                                       file_mounts=mounts)
        self.assertIn(f"{fmri[0]['file']}:{fmri[0]['target']}:ro", apptainer)
        docker = _container_command("docker", "nipreps/fmriprep:25.1.3", Path("/b"), Path("/o"), None, ["x"],
                                    file_mounts=mounts)
        self.assertIn(f"type=bind,src={fmri[0]['file']},dst={fmri[0]['target']},readonly", docker)

    def test_fmriprep_default_args_and_visit_filter_by_version(self):
        from unifiedneuroprep.fmriprep_patches import DEFAULT_FMRIPREP_ARGS
        from unifiedneuroprep.fmriprep_visits import visit_filter
        self.assertEqual(DEFAULT_FMRIPREP_ARGS, ("--ignore", "t2w", "flair", "--no-submm-recon"))
        self.assertEqual(visit_filter("ses-1", "25.1.3")["fmap"], {"session": "1"})
        self.assertEqual(visit_filter("ses-1", "25.2.7")["fmap"], {})
        self.assertEqual(visit_filter("ses-1", "25.2.7")["bold"], {"session": "1"})
        self.assertEqual(visit_filter("ses-1", None)["fmap"], {"session": "1"})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('[project]\nname = "S"\nbids = "bids"\noutput = "out"\nmodalities = ["fmri"]\n'
                              '[execution]\nfmriprep_args = ["--ignore", "t2w"]\n')
            self.assertEqual(load_project(config).fmriprep_args, ("--ignore", "t2w"))
            config.write_text(config.read_text().replace('["--ignore", "t2w"]', '"--ignore t2w"'))
            with self.assertRaisesRegex(ValueError, "fmriprep_args"):
                load_project(config)

    def test_fmriprep_patches_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('[project]\nname = "S"\nbids = "bids"\noutput = "out"\nmodalities = ["fmri"]\n')
            self.assertTrue(load_project(config).fmriprep_patches)
            config.write_text(config.read_text() + "[execution]\nfmriprep_patches = false\n")
            self.assertFalse(load_project(config).fmriprep_patches)
            config.write_text(config.read_text().replace("false", '"no"'))
            with self.assertRaisesRegex(ValueError, "fmriprep_patches"):
                load_project(config)

    def test_qsirecon_receives_freesurfer_license(self):
        args = _qsirecon_args("dsi_studio_gqi", Path("/d"), Path("/r"), "sub-01", Path("/w"), 4, 8192,
                              Path("/lic/license.txt"))
        self.assertEqual(args[args.index("--fs-license-file") + 1], "/lic/license.txt")
        self.assertEqual(args[args.index("--participant-label") + 1], "01")
        self.assertNotIn("--fs-license-file", _qsirecon_args("dsi_studio_gqi", Path("/d"), Path("/r"), "sub-01",
                                                             Path("/w"), 4, 8192, None))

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
            (eeg / "sub-01_task-rest_eeg.json").write_text('{"PowerLineFrequency": 60}')
            config = root / "project.toml"
            config.write_text(f'''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["smri", "eeg"]

[execution]
backend = "local"

[eeg]
runtime = "python"
python = "{sys.executable}"
''')
            project = load_project(config)
            # No container engine for sMRI, so no Docker daemon probe reaches the patched subprocess.run.
            with patch("unifiedneuroprep.local.resources", return_value=(2, 4096)), \
                 patch("unifiedneuroprep.local.runtime", return_value=None):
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
            work = root / "short-work"
            script = root / "method.py"
            for path in (bids, out, work):
                path.mkdir()
            license_file.touch()
            script.touch()
            command = _container_command("docker", "tool:v1", bids, out, license_file,
                                         ["--version"], threads=2, memory_mb=8192,
                                         extra_mounts=(script,), writable_mounts=(work,))
            self.assertEqual(command[:3], ["docker", "run", "--rm"])
            self.assertIn("--cpus", command)
            self.assertIn("8192m", command)
            self.assertIn(f"type=bind,src={bids},dst={bids},readonly", command)
            self.assertIn(f"type=bind,src={license_file},dst={license_file},readonly", command)
            self.assertIn(f"type=bind,src={script},dst={script},readonly", command)
            self.assertIn(f"type=bind,src={work},dst={work}", command)
            self.assertNotIn(f"type=bind,src={work},dst={work},readonly", command)
            apptainer = _container_command("apptainer", "tool.sif", bids, out, license_file,
                                           ["--version"], extra_mounts=(script,),
                                           writable_mounts=(work,))
            self.assertIn(f"{script}:{script}:ro", apptainer)
            self.assertIn(f"{work}:{work}", apptainer)
            self.assertNotIn(f"{work}:{work}:ro", apptainer)

    def test_folders_named_like_bids_datatypes_get_a_neutral_mount(self):
        # PyBIDS reads the datatype from the first "dwi"/"anat"/... folder of the absolute path: under
        # <output>/dwi/derivatives QSIRecon saw the T1w as "dwi" and found no anatomy.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            out = root / "output" / "dwi"
            derivatives = out / "derivatives"
            for path in (bids, derivatives):
                path.mkdir(parents=True)
            args = [str(derivatives), f"{out}/recon", f"--x={derivatives}", f"{derivatives}2"]
            command = _container_command("apptainer", "tool.sif", bids, out, None, args,
                                         bids_roots=(derivatives,))
            mount = next(arg for arg in command if arg.startswith(f"{derivatives}:"))
            target = mount.split(":")[1]
            self.assertTrue(target.startswith("/unp_mnt/"))
            self.assertIn(f"{out}:{out}", command)  # outputs stay at their own path
            self.assertIn(f"{bids}:{bids}:ro", command)
            tail = command[-len(args):]
            self.assertEqual(tail, [target, f"{out}/recon", f"--x={target}", f"{derivatives}2"])
            docker = _container_command("docker", "tool:v1", bids, out, None, [str(derivatives)],
                                        bids_roots=(derivatives,))
            self.assertIn(f"type=bind,src={derivatives},dst={target}", docker)
            self.assertEqual(docker[-1], target)
            # A raw BIDS folder under ".../func/..." is the PyBIDS input of fMRIPrep and QSIPrep.
            raw = root / "func" / "bids"
            raw.mkdir(parents=True)
            command = _container_command("apptainer", "tool.sif", raw, out, None, [str(raw)])
            self.assertTrue(command[-1].startswith("/unp_mnt/"))
            self.assertIn(f"{raw}:{command[-1]}:ro", command)
            plain = _container_command("apptainer", "tool.sif", bids, root / "out", None, [str(bids)])
            self.assertFalse(any("/unp_mnt/" in arg for arg in plain))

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
backend = "local"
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


class SingularityFallbackTest(unittest.TestCase):
    """The Apptainer engine calls `singularity` (same syntax) when only that command is installed."""

    @staticmethod
    def _which(*tools):
        found = {name: f"/usr/bin/{name}" for name in tools}
        return patch("shutil.which", side_effect=lambda name, *a, **k: found.get(name))

    def test_engine_choice_and_command(self):
        from unifiedneuroprep.init_project import detect_runtime
        from unifiedneuroprep.local import runtime
        from unifiedneuroprep.runtimes import apptainer_command, engine_available, engine_command
        auto = SimpleNamespace(container_runtime="auto")
        with self._which("singularity"):
            self.assertEqual(apptainer_command(), "singularity")
            self.assertTrue(engine_available("apptainer"))
            self.assertFalse(engine_available("docker"))
            self.assertEqual(engine_command("apptainer"), "singularity")
            self.assertEqual(engine_command("docker"), "docker")
            self.assertEqual(runtime(auto, "fmriprep.sif"), "apptainer")
            self.assertEqual(runtime(auto, "nipreps/fmriprep:25.1.3"), "apptainer")
            self.assertEqual(runtime(SimpleNamespace(container_runtime="apptainer"), "x.sif"), "apptainer")
            self.assertEqual(detect_runtime("apptainer"), "apptainer")
            self.assertEqual(detect_runtime(), "apptainer")
            command = _container_command("apptainer", "fmriprep.sif", Path("/b"), Path("/o"), None, ["x"])
            self.assertEqual(command[:3], ["singularity", "run", "--cleanenv"])
            command = _container_command("apptainer", "tool.sif", Path("/b"), Path("/o"), None, ["x"],
                                         entry="python")
            self.assertEqual(command[:3], ["singularity", "exec", "--cleanenv"])
        with self._which("apptainer", "singularity"):
            self.assertEqual(engine_command("apptainer"), "apptainer")
            command = _container_command("apptainer", "fmriprep.sif", Path("/b"), Path("/o"), None, ["x"])
            self.assertEqual(command[0], "apptainer")
        with self._which():
            self.assertIsNone(apptainer_command())
            self.assertFalse(engine_available("apptainer"))
            self.assertEqual(engine_command("apptainer"), "apptainer")
            self.assertIsNone(runtime(auto, "fmriprep.sif"))
            self.assertEqual(detect_runtime(), "")

    def test_runtime_versions_record_singularity_only_as_stand_in(self):
        from unifiedneuroprep import reproducibility
        answer = subprocess.CompletedProcess([], 0, stdout="singularity-ce version 3.11.4\n", stderr="")
        reproducibility.runtime_versions.cache_clear()
        try:
            with self._which("singularity"), patch("subprocess.run", return_value=answer):
                versions = reproducibility.runtime_versions()
            self.assertEqual(set(versions), {"singularity"})
            reproducibility.runtime_versions.cache_clear()
            with self._which("apptainer", "singularity"), patch("subprocess.run", return_value=answer):
                versions = reproducibility.runtime_versions()
            self.assertEqual(set(versions), {"apptainer"})
        finally:
            reproducibility.runtime_versions.cache_clear()

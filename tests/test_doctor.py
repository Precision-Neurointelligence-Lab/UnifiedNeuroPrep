"""./run.sh doctor: read-only install self-check, tested without containers (shutil.which and subprocess mocked)."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import cli
from unifiedneuroprep.assistant import READ_TOOLS, Assistant
from unifiedneuroprep.chat import ChatProvider
from unifiedneuroprep.doctor import FAIL, INFO, OK, WARN, render, run_doctor


def _fake_run(daemon=True, cached=()):
    """subprocess.run stand-in: --version answers, docker info succeeds only with a daemon."""
    calls = []

    def run(command, *args, **kwargs):
        calls.append(list(command))
        name = Path(command[0]).name
        if command[1:2] == ["--version"]:
            return subprocess.CompletedProcess(command, 0, stdout=f"{name} version 9.9\n", stderr="")
        if command[1:2] == ["info"]:
            return subprocess.CompletedProcess(command, 0 if daemon else 1, stdout="27.0\n" if daemon else "",
                                               stderr="")
        if command[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(command, 0 if command[3] in cached else 1)
        raise AssertionError(f"unexpected command {command}")
    run.calls = calls
    return run


@contextlib.contextmanager
def _computer(tools=(), daemon=True, memory_gb=64.0, cached=(), reachable=True, env=None):
    found = {name: f"/usr/bin/{name}" for name in tools}
    fake = _fake_run(daemon, cached)
    clean = {key: value for key, value in os.environ.items()
             if key not in ("FS_LICENSE", "FREESURFER_HOME", "SLURM_JOB_ID", "UNIFIEDNEUROPREP_BACKEND")}
    clean.update(env or {})
    with patch("shutil.which", side_effect=lambda name, *a, **k: found.get(name)), \
         patch("subprocess.run", side_effect=fake), \
         patch("unifiedneuroprep.local._available_memory_gb", return_value=memory_gb), \
         patch("unifiedneuroprep.init_project.registry_reachable", return_value=reachable), \
         patch.dict(os.environ, clean, clear=True):
        yield fake


def _by_name(report, name):
    return [check for check in report["checks"] if check["name"] == name]


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        bids = self.root / "bids"
        (bids / "sub-01" / "ses-1" / "anat").mkdir(parents=True)
        (bids / "dataset_description.json").write_text('{"Name": "Toy", "BIDSVersion": "1.8.0"}')
        self.sif = self.root / "fmriprep.sif"
        self.sif.write_bytes(b"sif")
        self.license = self.root / "license.txt"
        self.license.write_text("license")
        self.config = self.root / "project.toml"
        self.write_config()

    def tearDown(self):
        self.tmp.cleanup()

    def write_config(self, extra="", fmriprep=None, license_file=None, output="out"):
        self.config.write_text(f'''[project]
name = "Toy"
bids = "bids"
output = "{output}"
modalities = ["smri"]

[execution]
backend = "local"
{extra}
[images]
fmriprep = "{fmriprep or self.sif}"

[tools]
fs_license = "{license_file or self.license}"
''')

    def test_ready_project_passes_and_writes_nothing(self):
        with _computer(tools=("apptainer",)) as fake:
            report = run_doctor(self.config)
        failures = [check for check in report["checks"] if check["status"] == FAIL]
        self.assertEqual(failures, [])
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(_by_name(report, "Image fmriprep")[0]["status"], OK)
        self.assertEqual(_by_name(report, "FreeSurfer license")[0]["status"], OK)
        self.assertEqual(_by_name(report, "Input")[0]["status"], OK)
        self.assertIn("writable", _by_name(report, "Output")[0]["detail"])
        self.assertEqual(_by_name(report, "Work path length")[0]["status"], OK)
        self.assertFalse((self.root / "out").exists(), "doctor must not create the output folder")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ["bids", "fmriprep.sif", "license.txt", "project.toml"])
        self.assertTrue(all(call[1:2] == ["--version"] for call in fake.calls))  # never pulls or builds
        self.assertIn("ready for ./run.sh plan", render(report))

    def test_no_runtime_fails_and_cli_json_exit_code(self):
        stdout = io.StringIO()
        with _computer(tools=(), reachable=False), contextlib.redirect_stdout(stdout):
            code = cli.main(["doctor", "--json"])
        report = json.loads(stdout.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(report["exit_code"], 1)
        self.assertEqual(_by_name(report, "Container runtime")[0]["status"], FAIL)
        self.assertEqual(_by_name(report, "Registry")[0]["status"], WARN)
        self.assertEqual(_by_name(report, "FreeSurfer license")[0]["status"], WARN)
        self.assertEqual(_by_name(report, "Slurm")[0]["status"], INFO)
        self.assertEqual(_by_name(report, "DICOM tools")[0]["status"] in (OK, WARN), True)
        self.assertIsNone(report["project"])

    def test_default_images_follow_runtime_and_registry_refs_only_warn(self):
        with _computer(tools=("apptainer",)):
            report = run_doctor()
        image = _by_name(report, "Image fmriprep")[0]
        self.assertEqual(image["status"], WARN)
        self.assertIn("docker://nipreps/fmriprep", image["detail"])
        self.assertIn("apptainer build", image["fix"])
        self.assertEqual(report["exit_code"], 0)
        with _computer(tools=("docker",), cached=("nipreps/fmriprep:25.1.3",)):
            report = run_doctor()
        self.assertEqual(_by_name(report, "Docker")[0]["status"], OK)
        self.assertEqual(_by_name(report, "Image fmriprep")[0]["status"], OK)
        self.assertEqual(_by_name(report, "Image qsiprep")[0]["status"], WARN)
        self.assertEqual(_by_name(report, "Image unifiedneuroprep")[0]["status"], INFO)

    def test_docker_without_daemon(self):
        with _computer(tools=("docker", "apptainer"), daemon=False):
            report = run_doctor()
        docker = _by_name(report, "Docker")[0]
        self.assertEqual(docker["status"], WARN)
        self.assertIn('container_runtime = "apptainer"', docker["fix"])
        with _computer(tools=("docker",), daemon=False):
            report = run_doctor()
        self.assertEqual(_by_name(report, "Docker")[0]["status"], FAIL)

    def test_singularity_only_runs_the_apptainer_engine(self):
        with _computer(tools=("singularity",)):
            report = run_doctor()
        apptainer = _by_name(report, "Apptainer")[0]
        self.assertEqual(apptainer["status"], OK)
        self.assertIn("singularity", apptainer["detail"])
        self.assertEqual(_by_name(report, "Container runtime"), [])
        self.write_config(extra='container_runtime = "apptainer"', fmriprep=self.sif, license_file=self.license)
        with _computer(tools=("singularity",)):
            report = run_doctor(self.config)
        self.assertEqual(_by_name(report, "Container runtime"), [])
        self.assertEqual(_by_name(report, "Image fmriprep")[0]["status"], OK)

    def test_apptainer_preferred_over_singularity(self):
        with _computer(tools=("apptainer", "singularity")):
            report = run_doctor()
        apptainer = _by_name(report, "Apptainer")[0]
        self.assertEqual(apptainer["status"], OK)
        self.assertNotIn("singularity", apptainer["detail"])

    def test_missing_image_and_license_fail(self):
        self.write_config(fmriprep=self.root / "missing.sif", license_file=self.root / "missing.txt")
        with _computer(tools=("apptainer",)):
            report = run_doctor(self.config)
        self.assertEqual(_by_name(report, "Image fmriprep")[0]["status"], FAIL)
        self.assertEqual(_by_name(report, "FreeSurfer license")[0]["status"], FAIL)
        self.assertEqual(report["exit_code"], 1)

    def test_license_in_environment_but_not_in_project(self):
        self.config.write_text(self.config.read_text().replace(f'fs_license = "{self.license}"', ""))
        with _computer(tools=("apptainer",), env={"FS_LICENSE": str(self.license)}):
            report = run_doctor(self.config)
        check = _by_name(report, "FreeSurfer license")[0]
        self.assertEqual(check["status"], WARN)
        self.assertIn("[tools]", check["fix"])

    def test_memory_local_fails_slurm_informs(self):
        with _computer(tools=("apptainer",), memory_gb=4.0):
            report = run_doctor(self.config)
        self.assertEqual(_by_name(report, "Memory")[0]["status"], FAIL)
        self.config.write_text(self.config.read_text().replace('backend = "local"', 'backend = "slurm"'))
        with _computer(tools=("apptainer", "sbatch", "squeue", "sacct"), memory_gb=4.0):
            report = run_doctor(self.config)
        self.assertEqual(_by_name(report, "Memory")[0]["status"], INFO)
        self.assertIn("job arrays", _by_name(report, "Slurm")[0]["detail"])
        with _computer(tools=("apptainer",)):
            report = run_doctor(self.config)
        self.assertEqual(_by_name(report, "Slurm")[0]["status"], FAIL)

    def test_long_work_path_fails_and_datatype_folder_is_info(self):
        long_work = self.root / ("nested-work-" * 12) / "dwi"
        self.write_config(extra=f'work_dir = "{long_work}"\n')
        with _computer(tools=("apptainer",)):
            report = run_doctor(self.config)
        self.assertEqual(_by_name(report, "Work path length")[0]["status"], FAIL)
        datatype = _by_name(report, "Datatype folder names")[0]
        self.assertEqual(datatype["status"], INFO)
        self.assertIn("neutral mount", datatype["detail"])
        self.assertFalse(long_work.exists())

    def test_input_without_description_and_unwritable_output(self):
        (self.root / "bids" / "dataset_description.json").unlink()
        locked = self.root / "locked"
        locked.mkdir()
        locked.chmod(0o500)
        self.write_config(output="locked/out")
        try:
            with _computer(tools=("apptainer",)):
                report = run_doctor(self.config)
        finally:
            locked.chmod(0o700)
        self.assertEqual(_by_name(report, "Input")[0]["status"], WARN)
        if os.geteuid() != 0:  # root can write anywhere
            self.assertEqual(_by_name(report, "Output")[0]["status"], FAIL)

    def test_invalid_project_is_reported_not_raised(self):
        self.config.write_text('[project]\nname = "Toy"\nbids = "nowhere"\noutput = "out"\n')
        with _computer(tools=("apptainer",)):
            report = run_doctor(self.config)
        check = _by_name(report, "project.toml")[0]
        self.assertEqual(check["status"], FAIL)
        self.assertIn("does not exist", check["detail"])
        self.assertTrue(_by_name(report, "Image fmriprep"))  # defaults still checked

    def test_assistant_doctor_tool(self):
        self.assertIn("doctor", READ_TOOLS)
        provider = ChatProvider("openai-compatible", "test-model", "https://example.org/v1/chat", "key")
        assistant = Assistant(self.config, provider, client=lambda *a, **k: "")
        with _computer(tools=("apptainer",)):
            result = assistant.call_tool("doctor", {})
        self.assertEqual(result["exit_code"], 0)
        self.assertTrue(any(check["name"] == "Image fmriprep" for check in result["checks"]))
        self.assertNotIn("Registry", [check["name"] for check in result["checks"]])


if __name__ == "__main__":
    unittest.main()

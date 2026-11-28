"""EEG host environment: lock split into required and optional pins, wheel-only install, doctor import check.

pip and the target interpreter are mocked; nothing is installed or imported for real.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import cli, eeg_env
from unifiedneuroprep.doctor import FAIL, OK, check_eeg_modules, run_doctor
from unifiedneuroprep.project import load_project

REPO = Path(__file__).resolve().parents[1]


def _probe_result(command, missing=()):
    modules = command[4:]
    payload = {name: ({"ok": False, "error": f"ModuleNotFoundError: No module named '{name}'"}
                      if name in missing else {"ok": True, "version": "1.0"}) for name in modules}
    return subprocess.CompletedProcess(command, 0, stdout=json.dumps(payload) + "\n", stderr="")


def _fake_run(missing=(), no_wheel=(), core_fails=False):
    """subprocess.run stand-in for pip install and the import probe."""
    calls = []

    def run(command, *args, **kwargs):
        calls.append(list(command))
        if command[1:2] == ["-B"]:
            return _probe_result(command, missing)
        if command[1:4] == ["-m", "pip", "install"]:
            pins = [part for part in command[4:] if not part.startswith("--")]
            if len(pins) > 1:
                return subprocess.CompletedProcess(command, 1 if core_fails else 0)
            if eeg_env.canonical(re.split(r"[=<>]", pins[0])[0]) in no_wheel:
                return subprocess.CompletedProcess(command, 1, stdout="",
                                                   stderr="ERROR: No matching distribution found\n")
            return subprocess.CompletedProcess(command, 0)
        if command[1:2] == ["--version"]:
            return subprocess.CompletedProcess(command, 0, stdout="tool version 9.9\n", stderr="")
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="")
    run.calls = calls
    return run


class LockTest(unittest.TestCase):
    def test_optional_and_required_pins_are_in_the_lock(self):
        names = {name for name, _ in eeg_env.read_lock()}
        for name in eeg_env.OPTIONAL:
            self.assertIn(name, names)
        for _, package in eeg_env.REQUIRED_MODULES + eeg_env.SOURCE_MODULES:
            self.assertIn(eeg_env.canonical(package), names)
        self.assertTrue(all(line.count("==") == 1 for _, line in eeg_env.read_lock()), "every pin is exact")

    def test_eeg_route_never_imports_the_optional_packages(self):
        files = list((REPO / "pipelines" / "eeg").rglob("*.py")) + list((REPO / "src").rglob("*.py"))
        pattern = re.compile(r"^\s*(import|from)\s+(netCDF4|cftime)\b", re.M)
        self.assertEqual([str(path) for path in files if pattern.search(path.read_text(errors="replace"))], [])

    def test_container_installs_the_whole_lock(self):
        dockerfile = (REPO / "containers" / "Dockerfile").read_text()
        self.assertIn("-r /tmp/eeg-requirements.lock.txt", dockerfile)

    def test_read_lock_skips_comments_and_canonicalizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "lock.txt"
            lock.write_text("# header\nnetCDF4==1.0  # note\n\nmne_icalabel==0.1\n")
            self.assertEqual(eeg_env.read_lock(lock), [("netcdf4", "netCDF4==1.0"), ("mne-icalabel", "mne_icalabel==0.1")])

    def test_glibc_detection(self):
        with patch("sys.platform", "linux"), patch("platform.libc_ver", return_value=("glibc", "2.17")):
            self.assertEqual(eeg_env.host_glibc(), (2, 17))
        with patch("sys.platform", "darwin"):
            self.assertIsNone(eeg_env.host_glibc())
            self.assertEqual(eeg_env.old_glibc_note(), "")


class InstallTest(unittest.TestCase):
    def setUp(self):
        glibc = patch("unifiedneuroprep.eeg_env.host_glibc", return_value=(2, 35))  # a current Linux host
        glibc.start()
        self.addCleanup(glibc.stop)

    def install(self, **kwargs):
        out = io.StringIO()
        fake = _fake_run(**kwargs)
        with patch("subprocess.run", side_effect=fake):
            code = eeg_env.install("/venv/bin/python", out=out)
        return code, out.getvalue(), fake.calls

    def test_old_glibc_stops_before_pip_with_container_hint(self):
        out = io.StringIO()
        with patch("unifiedneuroprep.eeg_env.host_glibc", return_value=(2, 17)), \
             patch("subprocess.run", side_effect=AssertionError("must not run pip")):
            code = eeg_env.install("/venv/bin/python", out=out)
            self.assertEqual(code, 1)
            self.assertIn("glibc 2.17", out.getvalue())
            self.assertIn('runtime = "apptainer"', out.getvalue())
            dry = io.StringIO()
            self.assertEqual(eeg_env.install("/venv/bin/python", dry_run=True, out=dry), 0)
            self.assertIn("Note: this host has glibc 2.17", dry.getvalue())
        fake = _fake_run()
        with patch("unifiedneuroprep.eeg_env.host_glibc", return_value=(2, 17)), \
             patch("subprocess.run", side_effect=fake):
            self.assertEqual(eeg_env.install("/venv/bin/python", host_check=False, out=io.StringIO()), 0)
        self.assertTrue(fake.calls)

    def test_missing_netcdf4_wheel_is_skipped_and_succeeds(self):
        code, text, calls = self.install(no_wheel=("netcdf4",))
        self.assertEqual(code, 0)
        core = calls[0]
        self.assertEqual(core[:6], ["/venv/bin/python", "-m", "pip", "install", "--no-deps", "--only-binary=:all:"])
        self.assertFalse(any(part.lower().startswith(("netcdf4", "cftime")) for part in core))
        self.assertIn("mne==1.13.2", core)
        self.assertIn("Skipped netCDF4==", text)
        self.assertIn("EEG results are unchanged", text)
        self.assertIn("No matching distribution", text)
        self.assertNotIn("Skipped cftime", text)
        self.assertIn("EEG environment ready", text)
        self.assertIn('runtime = "python"', text)
        probe = calls[-1]
        self.assertEqual(probe[1], "-B")
        for module in ("mne", "pyprep", "mne_icalabel", "onnxruntime", "mne_connectivity", "xarray"):
            self.assertIn(module, probe)

    def test_full_lock_installs_everything_when_wheels_exist(self):
        code, text, calls = self.install()
        self.assertEqual(code, 0)
        installed = [part for call in calls if call[1:4] == ["-m", "pip", "install"] for part in call[6:]]
        self.assertEqual(sorted(installed), sorted(line for _, line in eeg_env.read_lock()))
        self.assertNotIn("Skipped", text)

    def test_core_failure_stops(self):
        code, text, calls = self.install(core_fails=True)
        self.assertEqual(code, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn("container route", text)

    def test_missing_module_after_install_fails(self):
        code, text, _ = self.install(missing=("onnxruntime",))
        self.assertEqual(code, 1)
        self.assertIn("onnxruntime (ModuleNotFoundError", text)

    def test_cli_dry_run_runs_nothing(self):
        out = io.StringIO()
        with patch("subprocess.run", side_effect=AssertionError("must not run")), contextlib.redirect_stdout(out), \
             patch("unifiedneuroprep.eeg_env.host_glibc", return_value=(2, 35)):
            code = cli.main(["eeg-env", "/venv/bin/python", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("--no-deps --only-binary=:all:", out.getvalue())
        self.assertIn("Would run (skipped if no wheel): /venv/bin/python -m pip install --no-deps "
                      "--only-binary=:all: netCDF4==", out.getvalue())


class DoctorEegModulesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "bids" / "sub-01" / "eeg").mkdir(parents=True)
        (self.root / "bids" / "dataset_description.json").write_text('{"Name": "Toy", "BIDSVersion": "1.8.0"}')
        self.python = self.root / "venv" / "bin" / "python"
        self.python.parent.mkdir(parents=True)
        self.python.write_text("")
        self.config = self.root / "project.toml"
        glibc = patch("unifiedneuroprep.eeg_env.host_glibc", return_value=(2, 35))
        glibc.start()
        self.addCleanup(glibc.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def project(self, source=False, runtime="python"):
        self.config.write_text(f'''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["eeg"]

[execution]
backend = "local"

[eeg]
runtime = "{runtime}"
python = "{self.python}"
source = {str(source).lower()}
''')
        return load_project(self.config)

    def test_all_modules_import(self):
        fake = _fake_run()
        with patch("subprocess.run", side_effect=fake):
            checks = check_eeg_modules(self.project())
        self.assertEqual([(c.name, c.status) for c in checks], [("EEG modules", OK)])
        self.assertIn("pyprep 1.0", checks[0].detail)
        probed = fake.calls[0][4:]
        self.assertNotIn("mne_connectivity", probed)
        self.assertEqual(fake.calls[0][:2], [str(self.python), "-B"])

    def test_each_missing_module_is_a_fail_with_hint(self):
        with patch("subprocess.run", side_effect=_fake_run(missing=("pyprep", "mne_icalabel"))):
            checks = check_eeg_modules(self.project())
        self.assertEqual([(c.name, c.status) for c in checks],
                         [("EEG module pyprep", FAIL), ("EEG module mne_icalabel", FAIL)])
        self.assertIn("No module named 'pyprep'", checks[0].detail)
        self.assertIn(f"./run.sh eeg-env {self.python}", checks[0].fix)
        self.assertIn("mne-icalabel", checks[1].fix)

    def test_old_glibc_hint_points_to_the_container(self):
        with patch("unifiedneuroprep.eeg_env.host_glibc", return_value=(2, 17)), \
             patch("subprocess.run", side_effect=_fake_run(missing=("numpy",))):
            checks = check_eeg_modules(self.project())
        self.assertEqual([(c.name, c.status) for c in checks], [("EEG module numpy", FAIL)])
        self.assertIn("glibc 2.17", checks[0].fix)
        self.assertIn('runtime = "apptainer"', checks[0].fix)
        self.assertNotIn("eeg-env", checks[0].fix)

    def test_source_adds_connectivity_modules(self):
        with patch("subprocess.run", side_effect=_fake_run(missing=("mne_connectivity",))):
            checks = check_eeg_modules(self.project(source=True))
        self.assertEqual([(c.name, c.status) for c in checks], [("EEG module mne_connectivity", FAIL)])

    def test_interpreter_that_cannot_run_the_probe_fails(self):
        broken = lambda command, *a, **k: subprocess.CompletedProcess(command, 1, stdout="",  # noqa: E731
                                                                      stderr="Segmentation fault\n")
        with patch("subprocess.run", side_effect=broken):
            checks = check_eeg_modules(self.project())
        self.assertEqual([(c.name, c.status) for c in checks], [("EEG modules", FAIL)])
        self.assertIn("Segmentation fault", checks[0].detail)
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("python", 1)):
            self.assertIn("longer than", check_eeg_modules(self.project())[0].detail)

    def test_run_doctor_reports_modules_only_for_host_python(self):
        clean = {k: v for k, v in os.environ.items() if k not in ("SLURM_JOB_ID", "UNIFIEDNEUROPREP_BACKEND")}
        with patch("subprocess.run", side_effect=_fake_run(missing=("onnxruntime",))), \
             patch("shutil.which", return_value=None), patch.dict(os.environ, clean, clear=True):
            self.project()
            report = run_doctor(self.config, registry=False)
            names = {c["name"]: c["status"] for c in report["checks"]}
            self.assertEqual(names["EEG Python"], OK)
            self.assertEqual(names["EEG module onnxruntime"], FAIL)
            self.assertEqual(report["exit_code"], 1)
            self.project(runtime="docker")
            report = run_doctor(self.config, registry=False)
            self.assertFalse([c for c in report["checks"] if c["name"].startswith("EEG module")])


if __name__ == "__main__":
    unittest.main()

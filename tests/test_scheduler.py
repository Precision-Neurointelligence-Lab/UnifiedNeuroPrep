"""Slurm backend with fake sbatch / squeue / sacct / scancel executables (no real Slurm call is made)."""
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import scheduler
from unifiedneuroprep.inventory import discover
from unifiedneuroprep.local import prepare_work_folder
from unifiedneuroprep.project import load_project
from unifiedneuroprep.workflow import Stage

FAKE = r'''#!{python}
import json, os, sys
from pathlib import Path
here = Path(__file__).resolve().parent
name = Path(sys.argv[0]).name
with (here / "calls.jsonl").open("a") as log:
    log.write(json.dumps([name, *sys.argv[1:]]) + "\n")
if name == "sbatch":
    if (here / "sbatch_fail").exists():
        sys.stderr.write("sbatch: error: QOSMaxSubmitJobPerUserLimit\n"); sys.exit(1)
    is_array = any(item.startswith("--array=") for item in sys.argv[1:])
    arrays = here / "arrays_accepted"
    accepted = int(arrays.read_text()) if arrays.exists() else 0
    # sbatch_refuse_arrays: N = arrays after the first N are refused (a submit limit); finish jobs still fit.
    limit = here / "sbatch_refuse_arrays"
    if is_array and limit.exists() and accepted >= int(limit.read_text()):
        sys.stderr.write("sbatch: error: QOSMaxSubmitJobPerUserLimit\n"); sys.exit(1)
    if not is_array and (here / "sbatch_refuse_finish").exists():
        sys.stderr.write("sbatch: error: QOSMaxSubmitJobPerUserLimit\n"); sys.exit(1)
    if is_array:
        arrays.write_text(str(accepted + 1))
    counter = here / "counter"
    job = int(counter.read_text()) + 1 if counter.exists() else 1001
    counter.write_text(str(job))
    print(job)
elif name == "squeue":
    lines = (here / "squeue.txt").read_text().splitlines() if (here / "squeue.txt").exists() else []
    if "-j" in sys.argv:
        job = sys.argv[sys.argv.index("-j") + 1]
        found = [line for line in lines if line.split("|")[0].split("_")[0] == job]
        if (here / "squeue_fail").exists():
            sys.stderr.write("squeue: error: Socket timed out on send/recv operation\n"); sys.exit(1)
        if found:
            fmt = sys.argv[sys.argv.index("-o") + 1] if "-o" in sys.argv else "%A"
            state = found[0].split("|", 1)[1] if "|" in found[0] else ""
            print(fmt.replace("%A", job).replace("%i", job).replace("%T", state))
        else:
            sys.stderr.write("slurm_load_jobs error: Invalid job id specified\n"); sys.exit(1)
    else:
        print("\n".join(lines))
elif name == "sacct":
    print((here / "sacct.txt").read_text() if (here / "sacct.txt").exists() else "")
elif name == "sinfo":
    print((here / "sinfo.txt").read_text() if (here / "sinfo.txt").exists() else "")
'''


class FakeSlurm:
    def __init__(self, root: Path):
        self.bin = root / "fakebin"
        self.bin.mkdir()
        for name in ("sbatch", "squeue", "sacct", "scancel", "sinfo"):
            path = self.bin / name
            path.write_text(FAKE.replace("{python}", sys.executable))
            path.chmod(0o755)

    def env(self, **extra):
        env = {"PATH": str(self.bin), "USER": "tester", **extra}
        return patch.dict(os.environ, env)

    def calls(self, name=None):
        path = self.bin / "calls.jsonl"
        items = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
        return [item for item in items if name is None or item[0] == name]

    def queue(self, *lines):
        (self.bin / "squeue.txt").write_text("\n".join(lines) + "\n")

    def accounting(self, *lines):
        (self.bin / "sacct.txt").write_text("\n".join(lines) + "\n")

    def partitions(self, *lines):
        (self.bin / "sinfo.txt").write_text("\n".join(lines) + "\n")


def _project(root: Path, subjects=4, extra=""):
    for index in range(1, subjects + 1):
        anat = root / f"bids/sub-{index:02d}/ses-1/anat"
        anat.mkdir(parents=True)
        (anat / f"sub-{index:02d}_ses-1_T1w.nii.gz").touch()
    (root / "bids/dataset_description.json").write_text('{"Name": "Toy", "BIDSVersion": "1.8.0"}')
    config = root / "project.toml"
    config.write_text(f'''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["smri"]

[execution]
backend = "auto"

[slurm]
partition = "general"
max_concurrent = 10
{extra}
''')
    return config, load_project(config)


def _args(call):
    return {item.split("=", 1)[0]: item.split("=", 1)[1] if "=" in item else "" for item in call[1:]
            if item.startswith("--")}


class FakeSlurmCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.slurm = FakeSlurm(self.root)
        os.environ.pop("UNIFIEDNEUROPREP_BACKEND", None)

    def tearDown(self):
        self.tmp.cleanup()

    def _submit(self, project, config, left_out=(), complete=()):
        rows = discover(project.bids)
        stage = Stage("smri", len(rows), "ready", "", ("local container", "smri"), left_out=left_out)
        with patch("unifiedneuroprep.scheduler.unit_complete",
                   side_effect=lambda p, unit, r: unit.subject in complete):
            return scheduler.submit_project(project, config, [stage], rows, out=lambda *a: None)


class SchedulerTest(FakeSlurmCase):
    def test_auto_backend_uses_slurm_only_with_sbatch_outside_a_job(self):
        config, project = _project(self.root, 1)
        with self.slurm.env():
            os.environ.pop("SLURM_JOB_ID", None)
            self.assertEqual(scheduler.choose_backend(project), "slurm")
            os.environ["SLURM_JOB_ID"] = "77"
            self.assertEqual(scheduler.choose_backend(project), "local")
        with patch.dict(os.environ, {"PATH": str(self.root)}):
            os.environ.pop("SLURM_JOB_ID", None)
            self.assertEqual(scheduler.choose_backend(project), "local")
        from dataclasses import replace
        with self.slurm.env():
            os.environ.pop("SLURM_JOB_ID", None)
            self.assertEqual(scheduler.choose_backend(replace(project, backend="local")), "local")

    def test_pending_units_become_one_array_and_a_dependent_finish_job(self):
        config, project = _project(self.root, 4)
        with self.slurm.env():
            jobs = self._submit(project, config, left_out=(("sub-04", "ses-1", "preflight_error", "x"),),
                                complete={"sub-02"})
        self.assertEqual(jobs, {"smri": ["1001"], "finish": ["1002"]})
        array, finish = self.slurm.calls("sbatch")
        args = _args(array)
        self.assertEqual(args["--array"], "1-2%2")
        self.assertEqual((args["--cpus-per-task"], args["--mem"], args["--time"]), ("8", "64G", "20:00:00"))
        self.assertEqual(args["--partition"], "general")
        tasks = Path(array[-1]).read_text().splitlines()
        self.assertEqual([line.split("\t")[0] for line in tasks], ["smri:sub-01:ses-1", "smri:sub-03:ses-1"])
        self.assertIn("--unit", Path(array[-2]).read_text())
        self.assertEqual(_args(finish)["--dependency"], "afterany:1001")
        self.assertTrue((project.output / "smri/anat_bids/sub-01/ses-1/anat").is_dir())

    def test_rerun_while_queued_submits_nothing_twice(self):
        config, project = _project(self.root, 2)
        with self.slurm.env():
            self._submit(project, config)
            self.slurm.queue("1001_[1-2%2]|PENDING", "1002|PENDING")
            again = self._submit(project, config)
        self.assertEqual(again, {})
        self.assertEqual(len(self.slurm.calls("sbatch")), 2)

    def _finish(self, project, config, complete=()):
        with patch("unifiedneuroprep.scheduler.unit_complete",
                   side_effect=lambda p, unit, r: unit.subject in complete), \
             patch("unifiedneuroprep.scheduler._final_steps") as final:
            scheduler.finish(project, config, out=lambda *a: None)
        return final

    def test_finish_retries_timeout_with_more_time_and_never_retries_data_errors(self):
        config, project = _project(self.root, 3)
        with self.slurm.env():
            self._submit(project, config)
            attempts = scheduler.state_dir(project) / "attempts"
            attempts.mkdir(parents=True)
            (attempts / "1001_2.json").write_text(json.dumps({"status": "failed",
                                                              "error": "FreeSurfer error: talairach failed"}))
            self.slurm.accounting("1001_1|TIMEOUT", "1001_2|FAILED", "1001_3|OUT_OF_MEMORY")
            final = self._finish(project, config)
        final.assert_not_called()
        retry_calls = self.slurm.calls("sbatch")[2:]
        sizes = sorted((_args(call)["--time"], _args(call)["--mem"]) for call in retry_calls if "--array" in _args(call))
        # Lab rule: every retry gets 2 x the time and 1.5 x the memory, so both retries share one array.
        self.assertEqual(sizes, [("40:00:00", "96G")])
        retry_array = next(call for call in retry_calls if "--array" in _args(call))
        self.assertTrue(_args(retry_array)["--array"].startswith("1-2"))
        self.assertIn("--requeue", retry_array)
        self.assertIn("--dependency", _args(retry_calls[-1]))
        state = scheduler.load_state(project)
        self.assertEqual(state["units"]["smri:sub-02:ses-1"]["status"], "left_out")
        self.assertIn("talairach", state["units"]["smri:sub-02:ses-1"]["reason"])
        self.assertEqual(state["units"]["smri:sub-01:ses-1"]["retries"], 1)
        reasons = scheduler.left_out_reasons(project, "smri")
        self.assertIn("not retried", reasons[("sub-02", "ses-1")][0])
        # A later run keeps the data error out unless asked.
        with self.slurm.env():
            self.slurm.queue("1003_[1]|PENDING", "1004_[1]|PENDING", "1005|PENDING")
            self.assertEqual(self._submit(project, config), {})

    def test_file_system_error_retries_with_a_clean_work_folder(self):
        config, project = _project(self.root, 1)
        with self.slurm.env():
            self._submit(project, config)
            log = Path(scheduler.load_state(project)["units"]["smri:sub-01:ses-1"]["attempts"][0]["log"])
            log.write_text("OSError: [Errno 116] Stale file handle\n")
            self.slurm.accounting("1001_1|FAILED")
            self._finish(project, config)
        retry = [call for call in self.slurm.calls("sbatch") if "--array" in _args(call)][-1]
        self.assertEqual(Path(retry[-1]).read_text(), "smri:sub-01:ses-1\tclean\n")

    def test_at_most_three_retries(self):
        config, project = _project(self.root, 1)
        with self.slurm.env():
            self._submit(project, config)
            with scheduler.locked_state(project) as state:
                state["units"]["smri:sub-01:ses-1"]["retries"] = 3
            self.slurm.accounting("1001_1|TIMEOUT")
            final = self._finish(project, config)
        self.assertEqual(len(self.slurm.calls("sbatch")), 2)
        record = scheduler.load_state(project)["units"]["smri:sub-01:ses-1"]
        self.assertEqual(record["status"], "left_out")
        self.assertIn("after 3 automatic retries", record["reason"])
        final.assert_called_once()
        self.assertTrue((project.output / "logs" / "status_report.txt").is_file())

    def test_finish_runs_final_steps_when_everything_is_complete(self):
        config, project = _project(self.root, 2)
        with self.slurm.env():
            self._submit(project, config)
            self.slurm.accounting("1001_1|COMPLETED", "1001_2|COMPLETED")
            final = self._finish(project, config, complete={"sub-01", "sub-02"})
        final.assert_called_once()
        self.assertEqual(len(self.slurm.calls("sbatch")), 2)

    def test_shareable_submission_reaches_the_finish_packages(self):
        config, project = _project(self.root, 2)
        rows = discover(project.bids)
        stage = Stage("smri", len(rows), "ready", "", ("local container", "smri"))
        with self.slurm.env(), patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
            scheduler.submit_project(project, config, [stage], rows, shareable=True, out=lambda *a: None)
            self.slurm.queue("1001_[1-2%2]|PENDING", "1002|PENDING")
            scheduler.submit_project(project, config, [stage], rows, out=lambda *a: None)  # submits nothing
        self.assertTrue(scheduler.load_state(project)["package_shareable"])
        options = []
        with patch("unifiedneuroprep.package.package_project",
                   side_effect=lambda *a, **k: options.append(k) or []), \
             patch("unifiedneuroprep.qc.write_qc", return_value=(project.output / "qc_summary.json", {"routes": []})), \
             patch("unifiedneuroprep.leftout.write_left_out"):
            scheduler._final_steps(project, lambda *a: None)
        self.assertEqual(options, [{"shareable": True}])

    def test_status_and_cancel(self):
        config, project = _project(self.root, 3)
        with self.slurm.env():
            self._submit(project, config)
            with scheduler.locked_state(project) as state:
                state["units"]["smri:sub-03:ses-1"].update(status="left_out", reason="FAILED: bad header")
                state["units"]["smri:sub-03:ses-1"]["attempts"][-1]["decision"] = "review"
            self.slurm.queue("1001_1|RUNNING", "1001_[2]|PENDING", "1002|PENDING")
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
                text = scheduler.status_text(project)
            self.assertRegex(text, r"smri\s+0\s+1\s+1\s+0\s+1\s+0")
            self.assertIn("1001 (smri array, round 0)", text)
            self.assertIn("1002 (finish)", text)
            self.assertIn("bad header", text)
            scheduler.cancel(project, out=lambda *a: None)
        self.assertEqual(self.slurm.calls("scancel")[-1][1:], ["1001", "1002"])
        self.assertEqual(scheduler.load_state(project)["units"]["smri:sub-01:ses-1"]["status"], "cancelled")

    def test_unit_task_is_idempotent_and_locked(self):
        config, project = _project(self.root, 1)
        lock = scheduler.state_dir(project) / "locks" / "smri_sub-01_ses-1"
        lock.mkdir(parents=True)
        (lock / "owner").write_text("555\n")
        with self.slurm.env(SLURM_JOB_ID="600", SLURM_ARRAY_JOB_ID="1001", SLURM_ARRAY_TASK_ID="1"):
            self.slurm.queue("555|RUNNING")
            with patch("unifiedneuroprep.local.run_stage") as run:
                self.assertEqual(scheduler.run_unit(project, config, "smri:sub-01:ses-1", out=lambda *a: None), 0)
                run.assert_not_called()
            record = json.loads((scheduler.state_dir(project) / "attempts/1001_1.json").read_text())
            self.assertEqual(record["status"], "busy")
            self.slurm.queue()  # the owner ended: the lock is taken over
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=True), \
                 patch("unifiedneuroprep.local.run_stage") as run:
                self.assertEqual(scheduler.run_unit(project, config, "smri:sub-01:ses-1", out=lambda *a: None), 0)
                run.assert_not_called()
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
                 patch("unifiedneuroprep.local.run_stage", side_effect=RuntimeError("FreeSurfer error")) as run:
                self.assertEqual(scheduler.run_unit(project, config, "smri:sub-01:ses-1", out=lambda *a: None), 1)
                self.assertFalse(run.call_args.kwargs["organize"])
        self.assertFalse(lock.exists())
        record = json.loads((scheduler.state_dir(project) / "attempts/1001_1.json").read_text())
        self.assertEqual(record["status"], "failed")

    def test_lock_owner_waiting_in_the_queue_does_not_keep_the_unit(self):
        """A task preempted and requeued after it took a unit lock is PENDING again and runs nothing: another task
        takes the unit over. A running owner or a failing squeue keeps it; the owner's own requeue takes it back."""
        config, project = _project(self.root, 1)
        lock = scheduler.state_dir(project) / "locks" / "smri_sub-01_ses-1"
        unit = "smri:sub-01:ses-1"

        def attempt(owner, state, me="600", fail=False):
            lock.mkdir(parents=True, exist_ok=True)
            (lock / "owner").write_text(owner + "\n")
            self.slurm.queue(f"{owner}|{state}" if state else "")
            flag = self.slurm.bin / "squeue_fail"
            flag.touch() if fail else flag.unlink(missing_ok=True)
            with self.slurm.env(SLURM_JOB_ID=me, SLURM_ARRAY_JOB_ID="1001", SLURM_ARRAY_TASK_ID="1"), \
                 patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
                 patch("unifiedneuroprep.local.run_stage") as run:
                scheduler.run_unit(project, config, unit, out=lambda *a: None)
                ran = run.called
            status = json.loads((scheduler.state_dir(project) / "attempts/1001_1.json").read_text())["status"]
            return ran, status == "busy"

        for state in ("PENDING", "REQUEUED", "REQUEUE_HOLD", "REQUEUE_FED"):
            self.assertEqual(attempt("555", state), (True, False), state)
            self.assertFalse(lock.exists())  # released by the task that took it over
        for state in ("RUNNING", "COMPLETING", "SUSPENDED"):
            self.assertEqual(attempt("555", state), (False, True), state)
        self.assertEqual(attempt("555", "", fail=True), (False, True))   # scheduler hiccup: never steal
        self.assertEqual(attempt("555", ""), (True, False))          # owner gone (invalid job id)
        self.assertEqual(attempt("600", "PENDING"), (True, False))   # its own requeue takes its lock back

    def test_job_alive_reads_the_queue_state(self):
        with self.slurm.env():
            self.slurm.queue("700|RUNNING", "701|PENDING", "702|REQUEUED", "703|CONFIGURING")
            self.assertTrue(scheduler._job_alive("700"))
            self.assertFalse(scheduler._job_alive("701"))
            self.assertFalse(scheduler._job_alive("702"))
            self.assertTrue(scheduler._job_alive("703"))
            self.assertFalse(scheduler._job_alive("704"))
            self.assertEqual(self.slurm.calls("squeue")[-1][1:], ["-h", "-j", "704", "-o", "%A %T"])
        # a local owner (no Slurm): alive while its process exists on this host
        import socket
        self.assertTrue(scheduler._job_alive(f"pid:{socket.gethostname()}:{os.getpid()}"))
        self.assertTrue(scheduler._job_alive("pid:another-host:1"))

    def test_cli_run_submits_on_slurm_and_status_reports(self):
        from unifiedneuroprep.cli import main
        import contextlib, io
        config, project = _project(self.root, 2)
        stage = Stage("smri", 2, "ready", "", ("local container", "smri"))
        with self.slurm.env(), patch("unifiedneuroprep.cli.make_plan", return_value=[stage]), \
             patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
             contextlib.redirect_stdout(io.StringIO()) as shown:
            os.environ.pop("SLURM_JOB_ID", None)
            self.assertEqual(main(["run", str(config)]), 0)
            self.slurm.queue("1001_[1-2%2]|PENDING", "1002|PENDING")
            self.assertEqual(main(["status", str(config)]), 0)
        self.assertEqual(len(self.slurm.calls("sbatch")), 2)
        self.assertIn("2 unit(s) submitted (array 1001)", shown.getvalue())
        self.assertRegex(shown.getvalue(), r"smri\s+0\s+2\s+0")
        self.assertTrue((project.output / "metadata/sessions.csv").is_file())

    def test_refused_retry_goes_to_left_out(self):
        config, project = _project(self.root, 1)
        with self.slurm.env():
            self._submit(project, config)
            self.slurm.accounting("1001_1|NODE_FAIL")
            (self.slurm.bin / "sbatch_fail").touch()
            self._finish(project, config)
        record = scheduler.load_state(project)["units"]["smri:sub-01:ses-1"]
        self.assertEqual(record["status"], "left_out")
        self.assertIn("QOSMaxSubmitJobPerUserLimit", record["reason"])


class PolicyTest(unittest.TestCase):
    def test_decisions(self):
        nothing = {"memory": False, "time": False, "fixable": False, "infra": False}
        self.assertEqual(scheduler.decide("TIMEOUT", nothing, 0), "retry")
        self.assertEqual(scheduler.decide("PREEMPTED", nothing, 2), "retry")
        self.assertEqual(scheduler.decide("FAILED", nothing, 0), "review")
        self.assertEqual(scheduler.decide("FAILED", {**nothing, "infra": True}, 0), "retry_clean")
        self.assertEqual(scheduler.decide("FAILED", {**nothing, "memory": True}, 0), "retry")
        self.assertEqual(scheduler.decide("TIMEOUT", nothing, 3), "max_retries")
        self.assertEqual(scheduler.decide("FAILED", nothing, 3), "review")
        self.assertEqual(scheduler.decide("RUNNING", nothing, 0), "alive")

    def test_time_helpers_and_route_defaults(self):
        self.assertEqual(scheduler.hours("1-12:00:00"), 36)
        self.assertEqual(scheduler.hours("90"), 1.5)
        self.assertEqual(scheduler.format_hours(30), "30:00:00")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config, project = _project(root, 1, extra='[slurm.smri]\ntime = "4:00:00"\n')
            self.assertEqual(scheduler.route_resources(project, "smri"), (8, 64.0, "4:00:00"))
            self.assertEqual(scheduler.route_resources(project, "flair"), (8, 24.0, "16:00:00"))
            self.assertEqual(scheduler.route_resources(project, "eeg", eeg_subjects=20), (1, 8.0, "06:00:00"))
            from dataclasses import replace
            dwi = replace(project, recon_spec="auto", dwi_connectomes=("dsi_studio",))
            self.assertEqual(scheduler.route_resources(dwi, "dwi"), (8, 64.0, "35:00:00"))


class StaleWorkTest(unittest.TestCase):
    def test_work_folder_made_for_another_input_path_is_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "work/sub-01_ses-1"
            self.assertFalse(prepare_work_folder(folder, {"bids": "/old/bids"}))
            (folder / "nipype_cache").write_text("points at /old/bids")
            self.assertFalse(prepare_work_folder(folder, {"bids": "/old/bids"}))
            self.assertTrue((folder / "nipype_cache").exists())
            self.assertTrue(prepare_work_folder(folder, {"bids": "/new/bids"}))
            self.assertFalse((folder / "nipype_cache").exists())
            record = json.loads((folder / ".unifiedneuroprep_inputs.json").read_text())
            self.assertEqual(record, {"bids": "/new/bids"})
            legacy = Path(tmp) / "work/sub-02"
            legacy.mkdir()
            (legacy / "cache").touch()
            # A non-empty folder from an older version (no record) cannot be checked: it is cleared once.
            self.assertTrue(prepare_work_folder(legacy, {"bids": "/new/bids"}))
            self.assertFalse((legacy / "cache").exists())
            self.assertFalse(prepare_work_folder(legacy, {"bids": "/new/bids"}))
            empty = Path(tmp) / "work/sub-03"
            empty.mkdir()
            self.assertFalse(prepare_work_folder(empty, {"bids": "/new/bids"}))


def _eeg_project(root: Path, subjects=20, extra=""):
    for index in range(1, subjects + 1):
        eeg = root / f"bids/sub-{index:02d}/eeg"
        eeg.mkdir(parents=True)
        (eeg / f"sub-{index:02d}_task-rest_eeg.edf").touch()
    (root / "bids/dataset_description.json").write_text('{"Name": "Toy", "BIDSVersion": "1.8.0"}')
    config = root / "project.toml"
    config.write_text(f'''[project]
name = "ToyEEG"
bids = "bids"
output = "out"
modalities = ["eeg"]

[eeg]
runtime = "python"

[slurm]
partition = "general"
{extra}
''')
    return config, load_project(config)


class PartialSubmissionTest(FakeSlurmCase):
    """Gap 1: sbatch refuses part of a first submission."""

    def test_refused_array_keeps_accepted_ones_with_a_finish_job_and_next_run_submits_the_rest(self):
        config, project = _project(self.root, 4, extra="max_array_size = 2")
        with self.slurm.env():
            (self.slurm.bin / "sbatch_refuse_arrays").write_text("1")
            first = self._submit(project, config)
            self.assertEqual(first["smri"], ["1001"])
            self.assertEqual(first["finish"], ["1002"])
            self.assertEqual(first["not_submitted"], ["smri:sub-03:ses-1", "smri:sub-04:ses-1"])
            finish = [call for call in self.slurm.calls("sbatch") if "--array" not in _args(call)]
            self.assertEqual(_args(finish[0])["--dependency"], "afterany:1001")
            state = scheduler.load_state(project)
            self.assertEqual(state["units"]["smri:sub-03:ses-1"]["status"], "not_submitted")
            self.assertEqual(state["units"]["smri:sub-01:ses-1"]["status"], "submitted")
            self.slurm.queue("1001_[1-2%2]|PENDING", "1002|PENDING")
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
                text = scheduler.status_text(project)
            self.assertIn("Not submitted (sbatch refused them", text)
            (self.slurm.bin / "sbatch_refuse_arrays").unlink()
            second = self._submit(project, config)
        self.assertEqual(second, {"smri": ["1003"], "finish": ["1004"]})
        calls = self.slurm.calls("sbatch")
        retry_array = next(call for call in calls if _args(call).get("--job-name", "").endswith("-smri")
                           and call is not calls[0])
        self.assertEqual([line.split("\t")[0] for line in Path(retry_array[-1]).read_text().splitlines()],
                         ["smri:sub-03:ses-1", "smri:sub-04:ses-1"])
        self.assertEqual(_args(calls[-1])["--dependency"], "afterany:1003")  # 1001 already has finish job 1002

    def test_refused_finish_job_is_submitted_by_the_next_run_for_the_queued_arrays(self):
        config, project = _project(self.root, 2)
        with self.slurm.env():
            (self.slurm.bin / "sbatch_refuse_finish").touch()
            first = self._submit(project, config)
            self.assertEqual(first["smri"], ["1001"])
            self.assertNotIn("finish", first)
            self.assertIn("QOSMaxSubmitJobPerUserLimit", first["finish_refused"][0])
            (self.slurm.bin / "sbatch_refuse_finish").unlink()
            self.slurm.queue("1001_[1-2%2]|PENDING")
            second = self._submit(project, config)
        self.assertEqual(second, {"finish": ["1002"]})
        self.assertEqual(_args(self.slurm.calls("sbatch")[-1])["--dependency"], "afterany:1001")

    def test_cli_exits_1_when_part_of_the_submission_was_refused(self):
        from unifiedneuroprep.cli import main
        import contextlib, io
        config, project = _project(self.root, 2, extra="max_array_size = 1")
        stage = Stage("smri", 2, "ready", "", ("local container", "smri"))
        with self.slurm.env(), patch("unifiedneuroprep.cli.make_plan", return_value=[stage]), \
             patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
             contextlib.redirect_stdout(io.StringIO()) as shown, contextlib.redirect_stderr(io.StringIO()):
            os.environ.pop("SLURM_JOB_ID", None)
            (self.slurm.bin / "sbatch_refuse_arrays").write_text("1")
            self.assertEqual(main(["run", str(config)]), 1)
        self.assertIn("NOT submitted (sbatch refused)", shown.getvalue())
        self.assertIn("submits only the units not submitted", shown.getvalue())


class ThreadsTest(unittest.TestCase):
    """Gap 2: threads follow the Slurm allocation unless [execution].max_threads is set."""

    def _project(self, root: Path, execution="", slurm=""):
        (root / "bids/sub-01/anat").mkdir(parents=True)
        config = root / "project.toml"
        config.write_text(f'[project]\nname = "T"\nbids = "bids"\noutput = "out"\nmodalities = ["fmri"]\n'
                          f'[execution]\n{execution}\n[slurm]\n{slurm}\n')
        return load_project(config)

    def test_job_cpus_are_used_unless_max_threads_is_set(self):
        from unifiedneuroprep.local import resources
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project(Path(tmp))
            limited = self._project(Path(tmp) / "b", execution="max_threads = 4")
            with patch("os.sched_getaffinity", return_value=set(range(32)), create=True):
                with patch.dict(os.environ, {"SLURM_JOB_ID": "5", "SLURM_CPUS_PER_TASK": "16"}):
                    self.assertEqual(resources(project)[0], 16)
                    self.assertEqual(resources(limited)[0], 4)
                with patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("SLURM_JOB_ID", None)
                    self.assertEqual(resources(project)[0], 8)

    def test_plan_and_doctor_show_the_threads_a_task_uses(self):
        from unifiedneuroprep import local
        from unifiedneuroprep.doctor import check_resources
        with tempfile.TemporaryDirectory() as tmp:
            project = self._project(Path(tmp), slurm="[slurm.fmri]\ncpus = 16\n")
            limited = self._project(Path(tmp) / "b", execution="max_threads = 8", slurm="[slurm.fmri]\ncpus = 16\n")
            with patch("unifiedneuroprep.scheduler.choose_backend", return_value="slurm"):
                os.environ.pop("UNIFIEDNEUROPREP_IN_UNIT", None)
                threads, _, detail = local._plan_resources(project, "fmri")
                self.assertEqual(threads, 16)
                threads, _, detail = local._plan_resources(limited, "fmri")
                self.assertEqual(threads, 8)
                self.assertIn("max_threads 8 leaves CPUs idle", detail)
            cpu = check_resources(limited, "slurm")[0]
            self.assertIn("fmri 8 of 16", cpu.detail)
            self.assertIn("fmri 16", check_resources(project, "slurm")[0].detail)


class EEGArrayTest(FakeSlurmCase):
    """Gap 3: EEG runs as array tasks of a few subjects each, sized within the partition's time limit."""

    def test_default_eeg_task_time_no_longer_grows_with_the_study(self):
        config, project = _eeg_project(self.root, 3)
        self.assertEqual(scheduler.route_resources(project, "eeg"), (1, 8.0, "02:00:00"))
        self.assertEqual(scheduler.eeg_subjects_per_task(project), 8)
        self.assertEqual(scheduler.eeg_subjects_per_task(project, max_hours=1.0), 4)
        self.assertEqual(scheduler.task_resources(project, "eeg", 1.0), (1, 8.0, "01:00:00"))
        config, project = _eeg_project(self.root / "b", 3, extra='[slurm.eeg]\nsubjects_per_task = 40\n')
        self.assertEqual(scheduler.route_resources(project, "eeg"), (1, 8.0, "10:00:00"))
        self.assertEqual(scheduler.eeg_subjects_per_task(project, max_hours=4.0), 16)
        self.assertEqual(scheduler.task_resources(project, "eeg", 4.0), (1, 8.0, "04:00:00"))
        with self.assertRaises(ValueError):
            _eeg_project(self.root / "c", 1, extra='[slurm.eeg]\nsubjects_per_task = 0\n')

    def test_partition_limit_from_profile_key_or_sinfo(self):
        config, project = _eeg_project(self.root, 1, extra='max_time = "1-00:00:00"')
        self.assertEqual(scheduler.partition_max_hours(project), 24.0)
        config, project = _eeg_project(self.root / "b", 1)
        with self.slurm.env():
            self.assertIsNone(scheduler.partition_max_hours(project))  # sinfo prints nothing
            self.slurm.partitions("general|1:00:00")
            self.assertEqual(scheduler.partition_max_hours(project), 1.0)
            self.assertEqual(self.slurm.calls("sinfo")[-1][1:], ["-h", "-o", "%P|%l", "-p", "general"])
            from dataclasses import replace
            default = replace(project, slurm={})
            self.slurm.partitions("debug|30:00", "normal*|2-00:00:00", "long|infinite")
            self.assertEqual(scheduler.partition_max_hours(default), 48.0)

    def _submit_eeg(self, project, config):
        rows = discover(project.bids)
        stage = Stage("eeg", len(rows), "ready", "", ("bash", "run_local.sh"))
        with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
            return scheduler.submit_project(project, config, [stage], rows, out=lambda *a: None)

    def test_eeg_units_are_grouped_into_tasks_within_the_partition_limit(self):
        config, project = _eeg_project(self.root, 20)
        with self.slurm.env():
            jobs = self._submit_eeg(project, config)
            array = self.slurm.calls("sbatch")[0]
            self.assertEqual(jobs["eeg"], ["1001"])
            self.assertEqual((_args(array)["--array"], _args(array)["--time"]), ("1-3%3", "02:00:00"))
            lines = Path(array[-1]).read_text().splitlines()
            self.assertEqual(len(lines), 3)
            self.assertEqual(lines[0].split("\t")[0], ",".join(f"eeg:sub-{i:02d}" for i in range(1, 9)))
            state = scheduler.load_state(project)
            self.assertEqual(state["units"]["eeg:sub-10"]["attempts"][0]["task"], 2)
        config, project = _eeg_project(self.root / "b", 20)
        with self.slurm.env():
            self.slurm.partitions("general|1:00:00")
            self._submit_eeg(project, config)
            array = [call for call in self.slurm.calls("sbatch") if "--array" in _args(call)][-1]
            finish = self.slurm.calls("sbatch")[-1]
        self.assertEqual((_args(array)["--array"], _args(array)["--time"]), ("1-5%5", "01:00:00"))
        self.assertEqual(_args(finish)["--time"], "01:00:00")  # the finish job (12 h) is capped too

    def _fake_results(self, project, outcome):
        """Stand-in for the EEG script: writes the per-subject result files a --participants run writes."""
        def run(proj, units):
            folder = project.output / "eeg" / scheduler.EEG_UNITS
            folder.mkdir(parents=True, exist_ok=True)
            for unit in units:
                status = outcome.get(unit.subject, "success")
                row = {"subject": unit.subject, "session": "", "session_id": "", "recording": "r",
                       "condition": "continuous", "status": status, "error": "bad file" if status == "failed" else ""}
                (folder / f"{unit.subject}.json").write_text(json.dumps({"subject": unit.subject, "recordings": {
                    f"{unit.subject}/eeg/{unit.subject}_task-rest_eeg.edf": [row]}}))
            return 1 if "failed" in outcome.values() else 0
        return run

    def test_eeg_task_runs_its_subjects_once_and_judges_each(self):
        config, project = _eeg_project(self.root, 3)
        with self.slurm.env(SLURM_JOB_ID="700", SLURM_ARRAY_JOB_ID="1001", SLURM_ARRAY_TASK_ID="1"), \
             patch("unifiedneuroprep.scheduler._run_eeg_subjects",
                   side_effect=self._fake_results(project, {"sub-02": "failed"})) as run:
            code = scheduler.run_unit(project, config, "eeg:sub-01,eeg:sub-02,eeg:sub-03", out=lambda *a: None)
            self.assertEqual(code, 1)
            self.assertEqual([unit.subject for unit in run.call_args.args[1]], ["sub-01", "sub-02", "sub-03"])
            record = json.loads((scheduler.state_dir(project) / "attempts/1001_1.json").read_text())
            self.assertEqual({uid: item["status"] for uid, item in record["units"].items()},
                             {"eeg:sub-01": "complete", "eeg:sub-02": "failed", "eeg:sub-03": "complete"})
            self.assertIn("bad file", record["units"]["eeg:sub-02"]["error"])
            rows = discover(project.bids)
            self.assertTrue(scheduler.unit_complete(project, scheduler.Unit("eeg", "sub-01"), rows))
            self.assertFalse(scheduler.unit_complete(project, scheduler.Unit("eeg", "sub-02"), rows))
            # Changed input of sub-01: its marker no longer matches, so it is processed again.
            (project.bids / "sub-01/eeg/sub-01_task-rest_eeg.json").write_text("{}")
            self.assertFalse(scheduler.unit_complete(project, scheduler.Unit("eeg", "sub-01"), rows))
            run.reset_mock()
            self.assertEqual(scheduler.run_unit(project, config, "eeg:sub-01,eeg:sub-03", out=lambda *a: None), 0)
            self.assertEqual([unit.subject for unit in run.call_args.args[1]], ["sub-01"])  # sub-03 complete

    def test_finish_retries_only_the_subjects_a_timed_out_task_left_unfinished(self):
        config, project = _eeg_project(self.root, 3)
        with self.slurm.env():
            rows = discover(project.bids)
            stage = Stage("eeg", len(rows), "ready", "", ("bash", "run_local.sh"))
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
                scheduler.submit_project(project, config, [stage], rows, out=lambda *a: None)
            self.slurm.accounting("1001_1|TIMEOUT")
            with patch("unifiedneuroprep.scheduler.unit_complete",
                       side_effect=lambda p, unit, r: unit.subject == "sub-01"), \
                 patch("unifiedneuroprep.scheduler._final_steps"):
                scheduler.finish(project, config, out=lambda *a: None)
        retry = [call for call in self.slurm.calls("sbatch") if "--array" in _args(call)][-1]
        self.assertEqual(Path(retry[-1]).read_text(), "eeg:sub-02,eeg:sub-03\t\n")
        self.assertEqual(_args(retry)["--time"], "04:00:00")

    def test_finish_collects_the_eeg_route_index_from_the_subject_results(self):
        config, project = _eeg_project(self.root, 2)
        folder = project.output / "eeg" / scheduler.EEG_UNITS
        folder.mkdir(parents=True)
        script = Path(__file__).resolve().parents[1] / "pipelines/eeg/generic/preprocess.py"
        import importlib.util
        spec = importlib.util.spec_from_file_location("eeg_collect_check", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from unifiedneuroprep.workflow import eeg_env
        env = eeg_env(project, 1, None)
        config_dict = {"event_column": env["EEG_EVENT_COLUMN"], "open_labels": list(project.eeg_open_labels),
                       "closed_labels": list(project.eeg_closed_labels), "montage": "", "ica": True,
                       "source": False, "source_atlas": project.eeg_source_atlas, "line_freq": None,
                       "reference": "auto"}
        recording = project.bids / "sub-01/eeg/sub-01_task-rest_eeg.edf"
        module.write_units(project.output / "eeg", project.bids, {recording: [
            {"subject": "sub-01", "session": "", "session_id": "", "recording": recording.stem,
             "condition": "continuous", "status": "success", "duration_sec": 120.0}]}, config_dict, ["sub-01"])
        index = scheduler.collect_eeg(project)
        import csv
        with index.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([(row["subject"], row["status"]) for row in rows],
                         [("sub-01", "success"), ("sub-02", "failed")])
        self.assertIn("no EEG task result", rows[1]["error"])
        self.assertTrue((project.output / "eeg/processing_manifest.json").is_file())


class SharedWorkDirTest(unittest.TestCase):
    """Gap 4: projects sharing one work_dir never touch each other's work folders."""

    def _project(self, root: Path, name: str, output: str, work: Path):
        (root / "bids/sub-01/ses-1/anat").mkdir(parents=True, exist_ok=True)
        config = root / f"{name}.toml"
        config.write_text(f'[project]\nname = "{name}"\nbids = "bids"\noutput = "{output}"\nmodalities = ["smri"]\n'
                          f'[execution]\nwork_dir = "{work}"\n')
        return load_project(config)

    def test_each_project_has_its_own_token_folder(self):
        from unifiedneuroprep.local import unit_work_folders, work_directory, work_inputs, work_token
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root / "w"
            first = self._project(root, "A", "outA", shared)
            second = self._project(root, "B", "outB", shared)
            rows = discover(first.bids)
            work_a, issue = work_directory(first, "smri", rows)
            work_b, _ = work_directory(second, "smri", rows)
            self.assertIsNone(issue)
            self.assertEqual(work_a, shared / "smri" / work_token(first))
            self.assertNotEqual(work_a, work_b)
            self.assertRegex(work_token(first), r"^[0-9a-f]{8}$")
            self.assertEqual(work_token(first), work_token(self._project(root, "A", "outA", shared)))
            legacy = shared / "smri" / "sub-01_ses-1"  # made by an older version: not reused, not removed
            legacy.mkdir(parents=True)
            (legacy / "cache").touch()
            folder_a = unit_work_folders(work_a, "smri", "sub-01", "ses-1")[0]
            folder_b = unit_work_folders(work_b, "smri", "sub-01", "ses-1")[0]
            prepare_work_folder(folder_a, work_inputs(first))
            (folder_a / "cache").touch()
            self.assertFalse(prepare_work_folder(folder_b, work_inputs(second)))
            self.assertTrue((folder_a / "cache").exists())
            self.assertTrue((legacy / "cache").exists())
        with tempfile.TemporaryDirectory() as tmp:
            config, project = _project(Path(tmp), 1)
            self.assertEqual(work_directory(project, "smri", [])[0], project.output / "smri" / "work")


class RetrySelectionTest(FakeSlurmCase):
    """Gap 5: --retry-failed can select routes and units."""

    def test_labels_and_files(self):
        selection = scheduler.RetrySelection.build(labels=["sub-02", "fmri:sub-03:ses-2", "sub-04_ses-1"])
        unit = scheduler.Unit
        self.assertTrue(selection.matches(unit("smri", "sub-02", "ses-1")))
        self.assertTrue(selection.matches(unit("fmri", "sub-03", "ses-2")))
        self.assertFalse(selection.matches(unit("smri", "sub-03", "ses-2")))
        self.assertTrue(selection.matches(unit("dwi", "sub-04")))
        self.assertFalse(selection.matches(unit("smri", "sub-04", "ses-2")))
        by_route = scheduler.RetrySelection.build(routes=["dwi"])
        self.assertTrue(by_route.matches(unit("dwi", "sub-09")))
        self.assertFalse(by_route.matches(unit("smri", "sub-09", "ses-1")))
        table = self.root / "left_out.tsv"
        table.write_text("participant_id\tsession_id\tmodality\nsub-05\tses-1\tsmri\nsub-06\t\tdwi\n# note\n")
        self.assertEqual(scheduler.read_label_file(table), ["sub-05:ses-1", "sub-06"])
        with self.assertRaises(ValueError):
            scheduler.RetrySelection.build(labels=["05"])

    def _left_out(self, project, config, subjects):
        self._submit(project, config)
        with scheduler.locked_state(project) as state:
            for subject in subjects:
                record = state["units"][f"smri:{subject}:ses-1"]
                record["attempts"][-1]["decision"] = "review"
                record.update(status="left_out", reason="FAILED: x",
                              signature=scheduler.unit_signature(project, scheduler.Unit("smri", subject, "ses-1")))

    def test_only_selected_left_out_units_are_resubmitted(self):
        config, project = _project(self.root, 3)
        rows = discover(project.bids)
        stage = Stage("smri", len(rows), "ready", "", ("local container", "smri"))
        with self.slurm.env():
            self._left_out(project, config, ["sub-01", "sub-02", "sub-03"])
            selection = scheduler.RetrySelection.build(labels=["sub-02"])
            shown = []
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
                jobs = scheduler.submit_project(project, config, [stage], rows, retry_failed=selection,
                                                out=shown.append)
                array = self.slurm.calls("sbatch")[-2]
                self.assertEqual(Path(array[-1]).read_text(), "smri:sub-02:ses-1\t\n")
                self.assertIn("1 left-out unit(s) resubmitted", "\n".join(shown))
                self.assertEqual(jobs["smri"], ["1003"])
                state = scheduler.load_state(project)
                self.assertEqual(state["units"]["smri:sub-01:ses-1"]["status"], "left_out")
                with self.assertRaises(ValueError):
                    scheduler.submit_project(project, config, [stage], rows,
                                             retry_failed=scheduler.RetrySelection.build(routes=["dwi"]),
                                             out=lambda *a: None)

    def test_cli_selectors_need_retry_failed(self):
        from unifiedneuroprep.cli import main
        import contextlib, io
        config, project = _project(self.root, 1)
        with self.slurm.env(), contextlib.redirect_stdout(io.StringIO()), \
             contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertNotEqual(main(["run", str(config), "--retry-unit", "sub-01", "--dry-run"]), 0)
        self.assertIn("add --retry-failed", errors.getvalue())


if __name__ == "__main__":
    unittest.main()


class SacctBracketRecordTest(FakeSlurmCase):
    def test_pending_bracket_record_gives_every_task_a_state(self):
        self.slurm.accounting("100_1|COMPLETED", "100_2|FAILED", "100_[3-5,7%4]|PENDING", "101_[2]|PENDING",
                              "102_[bad]|PENDING")
        with self.slurm.env():
            states = scheduler.sacct_states(["100", "101", "102"])
        self.assertEqual(states["100_1"], "COMPLETED")
        self.assertEqual(states["100_2"], "FAILED")
        for index in (3, 4, 5, 7):
            self.assertEqual(states[f"100_{index}"], "PENDING")
        self.assertNotIn("100_6", states)
        self.assertEqual(states["101_2"], "PENDING")
        self.assertFalse([key for key in states if key.startswith("102_")])

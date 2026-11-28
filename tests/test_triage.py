"""Failure-signature catalog, triage report, signature-driven retry decisions, Slurm dry run, cluster profiles and
the doctor's partition / account / QOS checks. No real Slurm command is run: sbatch, squeue, sacct, sinfo and
sacctmgr are fakes or mocks."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep import scheduler, triage
from unifiedneuroprep.inventory import discover
from unifiedneuroprep.project import load_project
from unifiedneuroprep.workflow import Stage
from test_scheduler import FakeSlurm, _args, _project

REPO = Path(__file__).resolve().parents[1]


def _lesson_rows() -> dict[str, list[str]]:
    """First column of every table row of docs/LESSONS.md, per section heading."""
    rows: dict[str, list[str]] = {}
    section = ""
    for line in (REPO / "docs/LESSONS.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
            rows[section] = []
        elif line.startswith("| ") and section and not line.startswith("| What can go wrong") and \
                not line.startswith("| ---"):
            rows[section].append(line[2:].split(" | ", 1)[0])
    return rows


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.signatures = triage.load_signatures()

    def test_catalog_size_fields_and_unique_ids(self):
        self.assertGreaterEqual(len(self.signatures), 30)
        self.assertLessEqual(len(self.signatures), 60)
        self.assertEqual(len({item.id for item in self.signatures}), len(self.signatures))
        for item in self.signatures:
            self.assertIn(item.retry, triage.RETRY_CLASSES, item.id)
            self.assertTrue(item.cause.endswith("."), item.id)
            self.assertTrue(item.fix, item.id)
        self.assertEqual({item.retry for item in self.signatures}, set(triage.RETRY_CLASSES))

    def test_every_example_matches_its_own_pattern_only(self):
        for item in self.signatures:
            self.assertTrue(item.pattern.search(item.example), f"{item.id} does not match its example")
            for other in self.signatures:
                if other is not item:
                    self.assertIsNone(other.pattern.search(item.example),
                                      f"{other.id} also matches the example of {item.id}")
            route = "" if "any" in item.routes else item.routes[0]
            self.assertEqual(triage.classify("some output\n" + item.example + "\nmore output", route), item)

    def test_lesson_links_point_at_existing_rows(self):
        rows = _lesson_rows()
        linked = 0
        for item in self.signatures:
            if not item.lesson:
                continue
            section, _, row = item.lesson.partition(" :: ")
            self.assertIn(section, rows, f"{item.id}: no section {section!r} in docs/LESSONS.md")
            self.assertTrue(any(text.startswith(row) for text in rows[section]),
                            f"{item.id}: no row starting {row!r} in section {section!r}")
            linked += 1
        self.assertGreaterEqual(linked, 0.8 * len(self.signatures))

    def test_route_filter_states_and_priority(self):
        dwi_only = triage.by_id("qsirecon-no-shells")
        self.assertIsNone(triage.classify(dwi_only.example, "fmri"))
        self.assertEqual(triage.classify(dwi_only.example, "dwi"), dwi_only)
        self.assertEqual(triage.by_state("TIMEOUT").id, "slurm-time-limit")
        self.assertEqual(triage.by_state("OUT_OF_MEMORY").id, "slurm-oom-kill")
        self.assertIsNone(triage.by_state("FAILED"))
        # A scheduler kill explains the errors after it: the earlier catalog row wins.
        text = triage.by_id("freesurfer-surface-failed").example + "\n" + triage.by_id("slurm-oom-kill").example
        self.assertEqual(triage.classify(text).id, "slurm-oom-kill")
        self.assertEqual(triage.choose("TIMEOUT", "smri", ["freesurfer-talairach-failed"]).id, "slurm-time-limit")
        self.assertEqual(triage.choose("FAILED", "smri", ["freesurfer-talairach-failed", None]).id,
                         "freesurfer-talairach-failed")
        self.assertIsNone(triage.classify("FreeSurfer error: talairach failed"))  # not the real message

    def test_invalid_catalog_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.toml"
            path.write_text('[[signature]]\nid = "x"\npattern = "("\ncause = "c."\nfix = "f"\nretry = "retry"\n'
                            'example = "e"\n')
            with self.assertRaisesRegex(ValueError, "invalid pattern"):
                triage.load_signatures(path)
            path.write_text('[[signature]]\nid = "x"\npattern = "a"\ncause = "c."\nfix = "f"\nretry = "maybe"\n'
                            'example = "a"\n')
            with self.assertRaisesRegex(ValueError, "retry must be one of"):
                triage.load_signatures(path)

    def test_read_tail_reads_only_the_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.log"
            path.write_text("x" * 100 + "END")
            self.assertEqual(triage.read_tail(path, limit=3), "END")
            self.assertEqual(triage.read_tail(path, start=101), "ND")
            self.assertEqual(triage.read_tail(Path(tmp) / "missing.log"), "")

    def test_classify_a_log_file_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "task.log"
            path.write_text(triage.by_id("fs-stale-handle").example)
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(triage._cli(["--log", str(path)]), 0)
            self.assertEqual(json.loads(shown.getvalue())["retry_class"], "retry-clean")


class TalairachTest(unittest.TestCase):
    """A FreeSurfer Talairach failure the run ends with is a data problem, even when another log line looks
    rerun-fixable; recon-all's own second try inside the run (followed by the next autorecon1 steps) does not count."""
    TAL = triage.by_id("freesurfer-talairach-failed").example
    END = ("Manual Talairach alignment may be necessary, or include the -notal-check flag\n"
           "recon-all exited with ERRORS\n")
    nothing = {"memory": False, "time": False, "fixable": False, "infra": False}

    def test_final_failure_is_data_and_beats_rerun_fixable_lines(self):
        data = triage.by_id("freesurfer-talairach-failed")
        for line in ("/bin/sh: line 1: 4242 Killed  mri_nu_correct.mni", "Cannot allocate memory",
                     "BrokenProcessPool", "slurmstepd: error: *** JOB 1 CANCELLED DUE TO TIME LIMIT ***",
                     "slurmstepd: error: Detected 1 oom-kill event(s) in StepId=1.batch"):
            for text in (line + "\n" + self.TAL + "\n" + self.END, self.TAL + "\n" + self.END + line + "\n"):
                self.assertEqual(triage.classify(text, "smri"), data, line)
                self.assertEqual(triage.choose("FAILED", "smri", [], text), data, line)
        self.assertEqual(scheduler.decide("FAILED", {**self.nothing, "memory": True}, 0, signature=data), "review")
        # Slurm's own stop still decides, and file-system or user-decision rows keep catalog order.
        self.assertEqual(triage.choose("TIMEOUT", "smri", [], self.TAL).id, "slurm-time-limit")
        self.assertEqual(triage.classify("OSError: [Errno 5] Input/output error\n" + self.TAL).id, "fs-io-error")
        self.assertEqual(triage.classify("No space left on device\n" + self.TAL).id, "disk-full")
        self.assertEqual(triage.best("memory-allocation-failed", data), data)

    def test_other_talairach_messages(self):
        for text in ("talairach_afd: Talairach Transform: transforms/talairach.xfm *** FAILED *** (p=0.0012)",
                     "ERROR: Talairach Transform check FAILED", "ERROR: mpr2mni305 failed"):
            self.assertEqual(triage.classify(text, "fmri").id, "freesurfer-talairach-failed", text)

    def test_recovered_inside_the_run_does_not_count(self):
        recovered = (self.TAL + "\nINFO: retrying with another atlas\n#@# Talairach Failure Detection\n"
                     "#@# Nu Intensity Correction Wed Dec 25\n#@# Intensity Normalization\n")
        self.assertIsNone(triage.classify(recovered + "ERROR: some later step\n", "smri"))
        self.assertEqual(triage.classify(recovered + "slurmstepd: error: *** JOB 1 CANCELLED DUE TO TIME LIMIT ***",
                                         "smri").id, "slurm-time-limit")
        self.assertEqual(triage.classify(recovered + "Cannot allocate memory\n", "smri").id,
                         "memory-allocation-failed")
        # A later failure (the next attempt) after a recovered one counts again.
        self.assertEqual(triage.classify(recovered + self.TAL + "\n" + self.END, "smri").id,
                         "freesurfer-talairach-failed")

    def test_log_scan_over_two_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "a.log", Path(tmp) / "b.log"
            first.write_text("Cannot allocate memory\n")
            second.write_text("#@# Nu Intensity Correction\n" + self.TAL + "\n" + self.END)
            scan = scheduler.log_scan({str(first): 0, str(second): 0}, "smri")
            self.assertEqual(scan["failure"], "freesurfer-talairach-failed")
            self.assertTrue(scan["memory"])
            self.assertEqual(scheduler.decide("FAILED", scan, 0, signature=triage.by_id(scan["failure"])), "review")

    def test_unit_text_puts_tool_logs_in_time_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            logs = Path(tmp) / "smri" / "logs"
            logs.mkdir(parents=True)
            old, new = logs / "sub-01_ses-1_old.log", logs / "sub-01_ses-1_new.log"
            old.write_text(self.TAL + "\n" + self.END)
            new.write_text("#@# Nu Intensity Correction\nrecon-all finished without error\n")
            os.utime(old, (1_000_000, 1_000_000))
            text, evidence = triage.unit_text(SimpleNamespace(output=Path(tmp)), "smri", "sub-01", "ses-1")
            self.assertLess(text.index("talairach.xfm"), text.index("finished without error"))
            self.assertEqual(evidence, str(new))
            self.assertIsNone(triage.classify(text, "smri"))  # the newer run went past the Talairach check

    def test_fix_lists_the_checks_in_order(self):
        fix = triage.by_id("freesurfer-talairach-failed").fix
        steps = [fix.index(word) for word in ("1. Header", "2. Intensities", "3. A large field of view with the neck")]
        self.assertEqual(steps, sorted(steps))
        self.assertIn("Never use -notal-check", fix)

    def test_catalog_keys_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.toml"
            base = '[[signature]]\nid = "x"\npattern = "a"\ncause = "c."\nfix = "f"\nretry = "retry"\nexample = "a"\n'
            path.write_text(base + 'overrides = "yes"\n')
            with self.assertRaisesRegex(ValueError, "overrides must be true or false"):
                triage.load_signatures(path)
            path.write_text(base + 'cleared_by = "("\n')
            with self.assertRaisesRegex(ValueError, "invalid pattern"):
                triage.load_signatures(path)


class DecideTest(unittest.TestCase):
    nothing = {"memory": False, "time": False, "fixable": False, "infra": False}

    def test_signature_decides_failed_tasks_only(self):
        data = triage.by_id("freesurfer-talairach-failed")
        clean = triage.by_id("nipype-cache-damaged")
        resume = triage.by_id("freesurfer-empty-annotation")
        self.assertEqual(scheduler.decide("FAILED", self.nothing, 0, signature=data), "review")
        # A data signature beats a generic memory hint ("Killed") in the same log.
        self.assertEqual(scheduler.decide("FAILED", {**self.nothing, "memory": True}, 0, signature=data), "review")
        self.assertEqual(scheduler.decide("unknown", self.nothing, 0, signature=data), "review")
        self.assertEqual(scheduler.decide("FAILED", self.nothing, 0, signature=clean), "retry_clean")
        self.assertEqual(scheduler.decide("FAILED", self.nothing, 0, signature=resume), "retry")
        self.assertEqual(scheduler.decide("FAILED", self.nothing, 3, signature=resume), "max_retries")
        # Slurm's own stop (time, memory, preemption) keeps the older rule whatever the log says.
        self.assertEqual(scheduler.decide("TIMEOUT", self.nothing, 0, signature=data), "retry")
        self.assertEqual(scheduler.decide("RUNNING", self.nothing, 0, signature=data), "alive")
        # No signature: unchanged.
        self.assertEqual(scheduler.decide("FAILED", self.nothing, 0), "review")
        self.assertEqual(scheduler.decide("FAILED", {**self.nothing, "infra": True}, 0), "retry_clean")

    def test_log_scan_reports_the_best_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "a.log", Path(tmp) / "b.log"
            first.write_text("ok\n" + triage.by_id("freesurfer-talairach-failed").example + "\n")
            second.write_text(triage.by_id("fs-io-error").example + "\n")
            scan = scheduler.log_scan({str(first): 0, str(second): 0}, "smri")
            self.assertEqual(scan["failure"], "fs-io-error")
            self.assertTrue(scan["infra"])
            self.assertIsNone(scheduler.log_scan({str(first): first.stat().st_size}, "smri")["failure"])


class FinishTriageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.slurm = FakeSlurm(self.root)
        os.environ.pop("UNIFIEDNEUROPREP_BACKEND", None)

    def tearDown(self):
        self.tmp.cleanup()

    def _submit(self, project, config):
        rows = discover(project.bids)
        stage = Stage("smri", len(rows), "ready", "", ("local container", "smri"))
        with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
            return scheduler.submit_project(project, config, [stage], rows, out=lambda *a: None)

    def _log(self, project, unit, text):
        path = Path(scheduler.load_state(project)["units"][unit]["attempts"][-1]["log"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_finish_follows_the_retry_class_and_status_groups_by_cause(self):
        config, project = _project(self.root, 4)
        with self.slurm.env():
            self._submit(project, config)
            self._log(project, "smri:sub-01:ses-1", "recon-all\n" + triage.by_id("freesurfer-talairach-failed").example)
            self._log(project, "smri:sub-02:ses-1", triage.by_id("freesurfer-empty-annotation").example + "\nKilled")
            self._log(project, "smri:sub-03:ses-1", triage.by_id("disk-full").example)
            self._log(project, "smri:sub-04:ses-1", triage.by_id("freesurfer-talairach-failed").example)
            self.slurm.accounting("1001_1|FAILED", "1001_2|FAILED", "1001_3|FAILED", "1001_4|TIMEOUT")
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
                 patch("unifiedneuroprep.scheduler._final_steps"):
                scheduler.finish(project, config, out=lambda *a: None)
            units = scheduler.load_state(project)["units"]
            self.assertEqual(units["smri:sub-01:ses-1"]["status"], "left_out")
            self.assertEqual(units["smri:sub-01:ses-1"]["failure"], "freesurfer-talairach-failed")
            self.assertIn("data problem, not retried automatically", units["smri:sub-01:ses-1"]["reason"])
            self.assertIn("Fix:", units["smri:sub-01:ses-1"]["reason"])
            self.assertEqual(units["smri:sub-02:ses-1"]["retries"], 1)  # resumable FreeSurfer interruption
            self.assertEqual(units["smri:sub-03:ses-1"]["status"], "left_out")
            self.assertIn("needs a setting change", units["smri:sub-03:ses-1"]["reason"])
            # TIMEOUT stays a retry with more time even though the log names a data problem.
            self.assertEqual(units["smri:sub-04:ses-1"]["retries"], 1)
            self.assertEqual(units["smri:sub-04:ses-1"]["failure"], "slurm-time-limit")
            retry = [call for call in self.slurm.calls("sbatch") if "--array" in _args(call)][-1]
            self.assertEqual([line.split("\t")[0] for line in Path(retry[-1]).read_text().splitlines()],
                             ["smri:sub-02:ses-1", "smri:sub-04:ses-1"])
            self.slurm.queue()
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
                text = scheduler.status_text(project)
            self.assertIn("Failures by cause", text)
            self.assertRegex(text, r"1 x freesurfer-talairach-failed \[do-not-retry-data-problem\]")
            self.assertIn("smri:sub-01:ses-1 (left out)", text)
            self.assertIn("smri:sub-02:ses-1 (retrying)", text)
            self.assertRegex(text, r"1 x disk-full \[user-decision\]")
            self.assertIn("action: Free space", text)

            from unifiedneuroprep.cli import main
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(main(["triage", str(config), "--json"]), 0)
            report = json.loads(shown.getvalue())
            self.assertEqual(report["failures"], 4)
            counts = {group["id"]: group["count"] for group in report["groups"]}
            self.assertEqual(counts, {"freesurfer-talairach-failed": 1, "disk-full": 1,
                                      "freesurfer-empty-annotation": 1, "slurm-time-limit": 1})
            self.assertIn("docs/LESSONS.md", next(group for group in report["groups"]
                                                  if group["id"] == "disk-full")["lesson"])
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(main(["triage", str(config)]), 0)
            self.assertIn("4 failed unit(s), 4 cause(s)", shown.getvalue())
            self.assertIn("action:", shown.getvalue())

    def test_unmatched_failure_keeps_the_older_rule(self):
        config, project = _project(self.root, 2)
        with self.slurm.env():
            self._submit(project, config)
            self._log(project, "smri:sub-01:ses-1", "something odd\nKilled\n")
            self._log(project, "smri:sub-02:ses-1", "ValueError: unexpected header\n")
            self.slurm.accounting("1001_1|FAILED", "1001_2|FAILED")
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
                 patch("unifiedneuroprep.scheduler._final_steps"):
                scheduler.finish(project, config, out=lambda *a: None)
            units = scheduler.load_state(project)["units"]
            self.assertEqual(units["smri:sub-01:ses-1"]["retries"], 1)  # memory hint, as before
            self.assertIsNone(units["smri:sub-01:ses-1"]["failure"])
            self.assertEqual(units["smri:sub-02:ses-1"]["status"], "left_out")
            self.assertIn("data or workflow error", units["smri:sub-02:ses-1"]["reason"])
            report = triage.triage_report(project)
            self.assertEqual([group["id"] for group in report["groups"]], ["unclassified"])

    def test_refused_retry_is_classified_from_the_sbatch_message(self):
        config, project = _project(self.root, 1)
        with self.slurm.env():
            self._submit(project, config)
            self.slurm.accounting("1001_1|NODE_FAIL")
            (self.slurm.bin / "sbatch_fail").touch()
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
                 patch("unifiedneuroprep.scheduler._final_steps"):
                scheduler.finish(project, config, out=lambda *a: None)
        record = scheduler.load_state(project)["units"]["smri:sub-01:ses-1"]
        self.assertEqual(record["failure"], "slurm-submit-limit")

    def test_local_failed_run_record_is_triaged(self):
        config, project = _project(self.root, 1)
        qc, logs = project.output / "smri/qc", project.output / "smri/logs"
        qc.mkdir(parents=True)
        logs.mkdir(parents=True)
        log = logs / "sub-01_ses-1_smri.log"
        log.write_text("fMRIPrep started\n" + triage.by_id("fmriprep-report-axes").example + "\n")
        (qc / "sub-01_ses-1_smri.json").write_text(json.dumps({"status": "failed", "exit_code": 1, "log": str(log)}))
        failures = triage.collect_failures(project)
        self.assertEqual([(item["unit"], item["signature"], item["state"]) for item in failures],
                         [("smri:sub-01:ses-1", "fmriprep-report-axes", "failed")])

    def test_unit_task_records_the_signature_of_its_tool_logs(self):
        config, project = _project(self.root, 1)
        logs = project.output / "smri/logs"

        def fail(*args, **kwargs):
            logs.mkdir(parents=True, exist_ok=True)
            (logs / "sub-01_ses-1_smri.log").write_text(triage.by_id("freesurfer-stale-lock").example)
            raise RuntimeError("smri failed for sub-01")

        with self.slurm.env(SLURM_JOB_ID="600", SLURM_ARRAY_JOB_ID="1001", SLURM_ARRAY_TASK_ID="1"), \
             patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
             patch("unifiedneuroprep.local.run_stage", side_effect=fail), \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(scheduler.run_unit(project, config, "smri:sub-01:ses-1", out=lambda *a: None), 1)
        record = json.loads((scheduler.state_dir(project) / "attempts/1001_1.json").read_text())
        self.assertEqual(record["failure"], "freesurfer-stale-lock")


class DryRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.slurm = FakeSlurm(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_renders_everything_and_submits_nothing(self):
        config, project = _project(self.root, 3, extra='constraint = "cpu_a|cpu_b"\nsetup = ["module load x"]\n'
                                                       '[slurm.smri]\ntime = "10:00:00"\n')
        rows = discover(project.bids)
        stage = Stage("smri", 3, "ready", "", ("local container", "smri"))
        shown = []
        with self.slurm.env(), patch("unifiedneuroprep.scheduler.unit_complete",
                                     side_effect=lambda p, unit, r: unit.subject == "sub-02"):
            summary = scheduler.render_project(project, config, [stage], rows, out=shown.append)
        self.assertEqual(self.slurm.calls("sbatch"), [])
        self.assertFalse((scheduler.state_dir(project) / "state.json").exists())
        folder = scheduler.dry_run_dir(project)
        self.assertEqual(summary["routes"], [{"route": "smri", "units": 2, "complete": 1, "queued": 0,
                                              "left_out": 0}])
        array = summary["arrays"][0]
        self.assertEqual((array["tasks"], array["cpus"], array["mem"], array["time"]), (2, 8, "64G", "10:00:00"))
        self.assertIn("--partition=general", array["sbatch"])
        self.assertIn("--constraint=cpu_a|cpu_b", array["sbatch"])
        self.assertEqual(Path(array["task_list"]).read_text().splitlines(),
                         ["smri:sub-01:ses-1\t", "smri:sub-03:ses-1\t"])
        self.assertIn("module load x", (folder / "jobs/task.sh").read_text())
        submit = (folder / "submit.sh").read_text()
        self.assertIn("array1=$(sbatch --parsable", submit)
        self.assertIn("--dependency=afterany:${array1}", submit)
        self.assertEqual(json.loads((folder / "summary.json").read_text())["finish"]["after"], ["array1"])
        text = "\n".join(shown)
        self.assertIn("nothing submitted", text)
        self.assertRegex(text, r"array1\s+smri\s+2\s+8\s+64G\s+10:00:00")
        self.assertIn("afterany: array1", text)

    def test_dry_run_without_slurm_and_queued_units(self):
        config, project = _project(self.root, 2)
        rows = discover(project.bids)
        stage = Stage("smri", 2, "ready", "", ("local container", "smri"))
        with patch.dict(os.environ, {"PATH": str(self.root / "empty")}), \
             patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
            summary = scheduler.render_project(project, config, [stage], rows, out=lambda *a: None)
        self.assertIn("queue not checked", summary["note"])
        self.assertEqual(summary["arrays"][0]["tasks"], 2)
        # Units already queued are not rendered again.
        with self.slurm.env(), patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
            scheduler.submit_project(project, config, [stage], rows, out=lambda *a: None)
            self.slurm.queue("1001_[1-2%2]|PENDING", "1002|PENDING")
            before = (scheduler.state_dir(project) / "state.json").read_text()
            summary = scheduler.render_project(project, config, [stage], rows, out=lambda *a: None)
            self.assertEqual((scheduler.state_dir(project) / "state.json").read_text(), before)
        self.assertEqual(summary["arrays"], [])
        self.assertEqual(summary["routes"][0]["queued"], 2)

    def test_cli_run_dry_run(self):
        from unifiedneuroprep.cli import main
        config, project = _project(self.root, 1)
        stage = Stage("smri", 1, "ready", "", ("local container", "smri"))
        with self.slurm.env(), patch("unifiedneuroprep.cli.make_plan", return_value=[stage]), \
             patch("unifiedneuroprep.scheduler.unit_complete", return_value=False), \
             contextlib.redirect_stdout(io.StringIO()) as shown:
            os.environ.pop("SLURM_JOB_ID", None)
            self.assertEqual(main(["run", str(config), "--dry-run"]), 0)
        self.assertEqual(self.slurm.calls("sbatch"), [])
        self.assertIn("Dry run: nothing submitted", shown.getvalue())
        self.assertTrue((scheduler.dry_run_dir(project) / "submit.sh").is_file())


class ProfileTest(unittest.TestCase):
    def _load(self, slurm: str, files: dict | None = None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "bids/sub-01/anat").mkdir(parents=True)
        for name, text in (files or {}).items():
            (root / name).write_text(text)
        (root / "project.toml").write_text('[project]\nname = "P"\nbids = "bids"\noutput = "out"\n'
                                           'modalities = ["smri"]\n\n' + slurm)
        return load_project(root / "project.toml")

    def test_profile_values_and_explicit_overrides(self):
        project = self._load('[slurm]\nprofile = "cpu"\nqos = "long"\n[slurm.fmri]\nmem_gb = 48\n'
                             '[slurm.profiles.cpu]\naccount = "acct"\npartition = ["normal", "long"]\nqos = "normal"\n'
                             'constraint = "fast"\nsetup = ["module load apptainer"]\n'
                             '[slurm.profiles.cpu.fmri]\ntime = "24:00:00"\nmem_gb = 32\n'
                             '[slurm.profiles.gpu]\npartition = "gpu"\n')
        self.assertEqual(project.slurm["profile"], "cpu")
        self.assertEqual(project.slurm["account"], "acct")
        self.assertEqual(project.slurm["qos"], "long")
        self.assertEqual(project.slurm["fmri"], {"time": "24:00:00", "mem_gb": 48})
        self.assertEqual(scheduler.partition_text(project), "normal,long")
        self.assertEqual(scheduler.route_resources(project, "fmri"), (8, 48.0, "24:00:00"))
        args = scheduler._site_args(project)
        self.assertIn("--partition=normal,long", args)
        self.assertIn("--constraint=fast", args)

    def test_shared_profiles_file_and_errors(self):
        shared = '[profiles.site]\npartition = "normal"\nmax_time = "2-00:00:00"\n'
        project = self._load('[slurm]\nprofiles_file = "cluster.toml"\nprofile = "site"\n',
                             {"cluster.toml": shared})
        self.assertEqual((project.slurm["partition"], project.slurm["max_time"]), ("normal", "2-00:00:00"))
        with self.assertRaisesRegex(ValueError, "slurm.profile 'nope' is not defined"):
            self._load('[slurm]\nprofile = "nope"\n[slurm.profiles.cpu]\npartition = "normal"\n')
        with self.assertRaisesRegex(ValueError, "unknown key in slurm.profiles.cpu: colour"):
            self._load('[slurm.profiles.cpu]\ncolour = "red"\n')
        with self.assertRaisesRegex(ValueError, "profiles_file"):
            self._load('[slurm]\nprofiles_file = "missing.toml"\n')
        with self.assertRaisesRegex(ValueError, "partition must be a name or a list"):
            self._load('[slurm]\npartition = ["normal", "has space"]\n')
        # Without a profile everything works as before.
        self.assertEqual(self._load('[slurm]\npartition = "normal"\n').slurm, {"partition": "normal"})

    def test_example_profiles_file_loads(self):
        files = {"cluster.toml": (REPO / "examples/cluster-profiles.toml").read_text()}
        project = self._load('[slurm]\nprofiles_file = "cluster.toml"\nprofile = "cpu"\n', files)
        self.assertEqual(project.slurm["profile"], "cpu")
        self.assertTrue(project.slurm["partition"])


class DoctorSlurmTest(unittest.TestCase):
    def _project(self, slurm: dict):
        from types import SimpleNamespace
        return SimpleNamespace(slurm=slurm)

    def _queries(self, answers):
        def fake(command):
            key = " ".join(command)
            for pattern, value in answers.items():
                if re.search(pattern, key):
                    return value
            return None, f"{command[0]} not found"
        return patch("unifiedneuroprep.doctor._query", side_effect=fake)

    def test_partitions_constraint_account_and_qos(self):
        from unifiedneuroprep.doctor import FAIL, OK, check_slurm_settings
        answers = {r"^sinfo -h -o %R$": ("normal\ngpu\nnormal\n", ""),
                   r"^sinfo -h -a -o %R$": ("normal\ngpu\nprivate\n", ""),
                   r"^sinfo -h -o %f": ("cpu_a,ib\ncpu_b\n", ""),
                   r"show assoc": ("acct||normal,long\nacct|gpu|gpu_q\n", ""),
                   r"show qos": ("normal\nlong\ngpu_q\nother\n", "")}
        good = self._project({"partition": ["normal"], "constraint": "cpu_a|cpu_b", "account": "acct",
                              "qos": "long", "profile": "cpu"})
        with self._queries(answers), patch.dict(os.environ, {"USER": "tester"}):
            checks = check_slurm_settings(good, "slurm")
            self.assertEqual({check.status for check in checks}, {OK})
            bad = self._project({"partition": ["normal", "private", "nope"], "constraint": "cpu_c*2",
                                 "account": "other", "qos": "other"})
            checks = {(check.name, check.detail) for check in check_slurm_settings(bad, "slurm")
                      if check.status == FAIL}
        details = " | ".join(detail for _, detail in checks)
        self.assertIn("partition private exists but is not available to this user", details)
        self.assertIn("partition nope does not exist", details)
        self.assertIn("offers cpu_c", details)
        self.assertIn("account other is not associated with user tester", details)
        self.assertIn("QOS other is not allowed", details)

    def test_missing_commands_warn_on_slurm_and_stay_silent_locally(self):
        from unifiedneuroprep.doctor import WARN, check_slurm_settings
        project = self._project({"partition": "normal", "qos": "normal"})
        with self._queries({}):
            self.assertEqual({check.status for check in check_slurm_settings(project, "slurm")}, {WARN})
            self.assertEqual(check_slurm_settings(project, "local"), [])
        self.assertEqual(check_slurm_settings(self._project({"max_concurrent": 5}), "slurm"), [])

    def test_query_tolerates_timeouts_and_missing_commands(self):
        import subprocess
        from unifiedneuroprep import doctor
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("sinfo", 15)):
            self.assertIsNone(doctor._query(["sinfo", "-h"])[0])
        with patch("subprocess.run", side_effect=FileNotFoundError()):
            self.assertEqual(doctor._query(["sacctmgr"]), (None, "sacctmgr not found"))


if __name__ == "__main__":
    unittest.main()

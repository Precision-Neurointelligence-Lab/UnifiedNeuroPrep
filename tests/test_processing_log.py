"""Plain-language processing log: entries, step notes once, lock-safe appends, runner hooks, assistant tools."""
import contextlib
import io
import json
import multiprocessing
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep import processing_log as plog
from unifiedneuroprep import scheduler
from unifiedneuroprep.inventory import discover
from unifiedneuroprep.workflow import Stage, submit

import test_assistant
from test_assistant import tool
from test_scheduler import FakeSlurm, _project


def _append_many(output, worker):
    project = SimpleNamespace(output=Path(output), name="Toy")
    for index in range(15):
        plog.log_step(project, "fmri", "fmriprep", "done", [f"worker {worker} entry {index}"])


class NotesTest(unittest.TestCase):
    def test_notes_parse_without_problems_and_cover_every_logged_step(self):
        notes = plog.load()
        self.assertEqual(plog.problems(notes), [])
        ids = {note["id"] for note in notes}
        needed = {"all:dicom", "all:inventory", "all:qc", "all:package", "all:slurm", "all:finish",
                  "all:assistant", "all:extension"}
        needed |= {f"{route}:preflight" for route in ("smri", "fmri", "dwi", "eeg", "flair")}
        needed |= {f"{route}:{step}" for route, step in plog.MAIN_STEP.items()}
        needed |= {f"{route}:{step}" for route, rows in plog.RECORDS.items() for step, _, _ in rows}
        needed |= {"eeg:source", "fmri:roi", "fmri:denoise", "fmri:fc", "dwi:mrtrix", "dwi:dsi"}
        self.assertEqual(needed - ids, set())
        text = plog.notes_file().read_text(encoding="utf-8")
        for private in ("SCRATCH", "GROUP_HOME", "module load", "--partition", "/home/", "rclone"):
            self.assertNotIn(private, text)

    def test_explain_returns_parts_of_a_main_step(self):
        result = plog.explain("fmri:connectivity")
        self.assertEqual(result["parts"], ["fmri:roi", "fmri:denoise", "fmri:fc"])
        self.assertIn("21 noise signals", result["text"])
        self.assertEqual(plog.explain("denoise")["id"], "fmri:denoise")
        with self.assertRaisesRegex(ValueError, "several routes"):
            plog.explain("preflight")
        with self.assertRaisesRegex(ValueError, "no notes"):
            plog.explain("fmri:nothing")


class LogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.output = Path(self.tmp.name) / "out"
        self.project = SimpleNamespace(output=self.output, name="Toy")

    def tearDown(self):
        self.tmp.cleanup()

    def text(self):
        return plog.log_path(self.output).read_text(encoding="utf-8")

    def test_entries_and_notes_only_once(self):
        with patch.dict(os.environ, {"SLURM_JOB_ID": "4242"}):
            self.assertTrue(plog.log_step(self.project, "fmri", "fmriprep", "started", ["3 visits", "", None]))
        os.environ.pop("SLURM_JOB_ID", None)
        self.assertTrue(plog.log_step(self.project, "fmri", "fmriprep", "done", ["3 visits complete"]))
        self.assertTrue(plog.log_step(self.project, "all", "qc", "done", ["fmri: 1 item(s) need review"]))
        text = self.text()
        self.assertTrue(text.startswith("# Toy: processing log"))
        self.assertEqual(text.count("# Toy: processing log"), 1)
        self.assertRegex(text, r"## \d{4}-\d\d-\d\d \d\d:\d\d · fMRI 1 fMRIPrep, one run per visit: started "
                               r"\(job 4242\)\n- 3 visits\n")
        self.assertRegex(text, r"· fMRI 1 fMRIPrep, one run per visit: done\n- 3 visits complete")
        self.assertRegex(text, r"· QC collection; a person decides: done\n")
        self.assertEqual(text.count("<!-- explained: fmri:fmriprep -->"), 1)
        self.assertEqual(text.count("**1 fMRIPrep, one run per visit.**"), 1)
        self.assertIn("> **Limitation:** Without field maps", text)
        self.assertEqual(text.count("<!-- explained: all:qc -->"), 1)

    def test_concurrent_writers_lose_nothing(self):
        context = multiprocessing.get_context("fork")
        workers = [context.Process(target=_append_many, args=(str(self.output), n)) for n in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(30)
        text = self.text()
        self.assertEqual(text.count("\n## "), 60)
        self.assertEqual(text.count("<!-- explained: fmri:fmriprep -->"), 1)
        self.assertEqual(text.count("# Toy: processing log"), 1)
        for n in range(4):
            self.assertIn(f"worker {n} entry 14", text)

    def test_never_raises(self):
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.output.write_text("a file, not a folder")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertFalse(plog.log_step(self.project, "fmri", "fmriprep", "done", ["x"]))
            self.assertFalse(plog.log_step(SimpleNamespace(), "fmri", "fmriprep"))
            self.assertFalse(plog.log_step(self.project, "fmri", "fmriprep", "exploded"))
        self.assertIn("processing log not written", err.getvalue())
        other = SimpleNamespace(output=Path(self.tmp.name) / "other", name="Toy")
        with patch.dict(os.environ, {"UNIFIEDNEUROPREP_STEP_NOTES": str(Path(self.tmp.name) / "missing.txt")}), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertTrue(plog.log_step(other, "fmri", "fmriprep", "done", ["written anyway"]))
        self.assertIn("step notes not read", err.getvalue())
        self.assertIn("written anyway", plog.log_path(other.output).read_text())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertTrue(plog.log_step(other, "fmri", "unknown_step", "info", ["no notes"]))
        self.assertIn("· fMRI unknown_step: info", plog.log_path(other.output).read_text())

    def test_plan_entry_counts_errors_left_out_and_warnings(self):
        table = self.output / "fmri" / "preflight.tsv"
        table.parent.mkdir(parents=True)
        table.write_text("level\tcode\tpath\tdetail\tparticipant_id\tsession_id\n"
                         "ERROR\tbad_tr\tx\ty\tsub-01\tses-1\nWARN\tno_slice_timing\tx\ty\tsub-02\tses-1\n"
                         "WARN\tno_fmap\tx\ty\tsub-02\tses-1\n")
        stages = [Stage("fmri", 4, "ready", "", left_out=(("sub-01", "ses-1", "preflight_error", "bad TR"),)),
                  Stage("dwi", 0, "blocked", "missing: qsiprep image"), Stage("eeg", 0, "skip", "no EEG")]
        plog.log_plan(self.project, stages)
        text = self.text()
        self.assertIn("fMRI 0 Pre-flight check: done\n- 1 errors (1 visits left out: preflight_error 1), "
                      "2 warnings\n", text)
        self.assertIn("nothing blocks: 4 visits can be processed", text)
        self.assertIn("DWI 0 Pre-flight check: stopped\n- 0 errors (0 visits left out), 0 warnings\n"
                      "- blocked: missing: qsiprep image", text)
        self.assertIn("EEG 0 Pre-flight check of the EEG files: info", text)


class RunHooksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_run_logs_start_counts_and_failed_visits(self):
        config, project = _project(self.root, 2)

        def fake_run(project, modality, rows, output, **_):
            qc = output / "qc"
            qc.mkdir(parents=True, exist_ok=True)
            (qc / "sub-01_ses-1_smri.json").write_text('{"status": "complete"}')
            (qc / "sub-02_ses-1_smri.json").write_text('{"status": "failed"}')
            (qc / "sub-01_ses-1_smri_surface.json").write_text('{"status": "complete"}')
            error = RuntimeError("1 smri visit(s) failed: sub-02_ses-1: FreeSurfer error")
            error.failures = ["sub-02_ses-1: FreeSurfer error: talairach failed"]
            raise error

        stage = Stage("smri", 2, "ready", "", ("local container", "smri"))
        with patch("unifiedneuroprep.local.run_stage", side_effect=fake_run), \
             self.assertRaisesRegex(ValueError, "failed stages"):
            submit(project, [stage])
        text = plog.log_path(project.output).read_text()
        self.assertIn("sMRI 1 Anatomy (fMRIPrep + FreeSurfer), one run per visit: started\n- 2 visits", text)
        self.assertIn(": done\n- 1 visit complete, 1 failed (run records", text)
        self.assertIn("sMRI 3 Brain structure numbers: done\n- 1 visit complete", text)
        self.assertIn(": warning\n- 1 of 2 visits failed; the other visits finished\n"
                      "- sub-02_ses-1: FreeSurfer error: talairach failed\n", text)

    def test_cli_inventory_plan_and_package_entries(self):
        from unifiedneuroprep.cli import main
        config, project = _project(self.root, 2)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            main(["inventory", str(config)])
            main(["plan", str(config)])
            main(["package", str(config)])
        text = plog.log_path(project.output).read_text()
        self.assertIn("Inventory of the input: done\n- 2 visits of 2 subjects (0 with several visits)", text)
        self.assertIn("sMRI 0 Pre-flight check: stopped\n- 2 errors (2 visits left out: preflight_error 2)", text)
        self.assertIn("Local packages: done\n- 1 local archive(s)", text)  # the pre-flight and left-out tables

    def test_slurm_submit_finish_and_cancel_entries(self):
        slurm = FakeSlurm(self.root)
        config, project = _project(self.root, 3)
        rows = discover(project.bids)
        stage = Stage("smri", 3, "ready", "", ("local container", "smri"))
        with slurm.env():
            os.environ.pop("SLURM_JOB_ID", None)
            with patch("unifiedneuroprep.scheduler.unit_complete", return_value=False):
                scheduler.submit_project(project, config, [stage], rows, out=lambda *a: None)
            attempts = scheduler.state_dir(project) / "attempts"
            attempts.mkdir(parents=True)
            (attempts / "1001_2.json").write_text(json.dumps({"status": "failed",
                                                              "error": "FreeSurfer error: talairach failed"}))
            slurm.accounting("1001_1|TIMEOUT", "1001_2|FAILED", "1001_3|COMPLETED")
            with patch.dict(os.environ, {"SLURM_JOB_ID": "1002"}), \
                 patch("unifiedneuroprep.scheduler.unit_complete",
                       side_effect=lambda p, unit, r: unit.subject == "sub-03"):
                scheduler.finish(project, config, out=lambda *a: None)
            slurm.queue("1003_[1]|PENDING", "1004|PENDING")
            scheduler.cancel(project, out=lambda *a: None)
        text = plog.log_path(project.output).read_text()
        self.assertIn("one run per visit: submitted\n- 3 visit(s), one task each (job array 1001; "
                      "3 x 8 CPU, 64G, 20:00:00)\n- 0 complete, 0 already queued or running, 0 left out earlier", text)
        self.assertIn("Slurm submission: submitted\n- 1 job array(s) 1001, round 0\n"
                      "- finish job 1002 starts when they have ended", text)
        self.assertIn("<!-- explained: all:slurm -->", text)
        self.assertIn("Finish job: retries and left-out units: done (job 1002)\n"
                      "- 3 ended task(s) classified: 1 complete, 1 to retry, 1 left out\n"
                      "- retry round 1: arrays 1003; next finish job 1004\n- retry: 1 x smri TIMEOUT\n"
                      "- left out: 1 x smri: FAILED (data or workflow error, not retried automatically): "
                      "FreeSurfer error: talairach failed", text)
        self.assertIn("Slurm submission: stopped\n- cancelled by ./run.sh cancel: jobs 1003, 1004", text)
        self.assertTrue((project.output / "logs" / "status_report.txt").is_file())
        self.assertFalse((project.output / "status_report.txt").exists())
        array = [call for call in slurm.calls("sbatch") if any(a.startswith("--array") for a in call)][0]
        self.assertIn(f"--output={project.output / 'logs' / 'slurm'}/smri_r0_%A_%a.out", array)

    def test_finish_final_steps_log_counts_qc_and_packages(self):
        config, project = _project(self.root, 1)
        qc = project.output / "smri" / "qc"
        qc.mkdir(parents=True)
        (qc / "sub-01_ses-1_smri.json").write_text('{"status": "complete"}')
        summary = {"routes": [{"modality": "smri", "attention": "Review native reports and derivatives"}]}
        archive = project.output / "packages/smri/Toy_smri.tar"
        with patch("unifiedneuroprep.qc.write_qc", return_value=(project.output / "qc_summary.json", summary)), \
             patch("unifiedneuroprep.package.package_project", return_value=[archive]):
            scheduler._final_steps(project, lambda *a: None)
        text = plog.log_path(project.output).read_text()
        self.assertIn("one run per visit: done\n- 1 visit complete (run records", text)
        self.assertIn("QC collection; a person decides: done\n- smri: Review native reports and derivatives", text)
        self.assertIn(f"Local packages: done\n- 1 local archive(s), each with a SHA-256 manifest.json beside it\n"
                      f"- {archive}\n- nothing is uploaded", text)


class AssistantLogToolsTest(unittest.TestCase):
    """The assistant fixtures of test_assistant, with the processing log tools."""
    setUp = test_assistant.AssistantTest.setUp
    tearDown = test_assistant.AssistantTest.tearDown
    assistant = test_assistant.AssistantTest.assistant

    def test_processing_log_and_explain_step_tools(self):
        project = SimpleNamespace(output=self.output, name="Study")
        plog.log_step(project, "fmri", "fmriprep", "submitted", ["2 visits, one task each (job array 77)"])
        plog.log_step(project, "all", "finish", "done", ["left out: 1 x fmri: FAILED: no field map"])
        assistant, client = self.assistant([
            tool("processing_log", lines=5), tool("processing_log", pattern="field map"),
            tool("explain_step", step="fmri:denoise"), tool("explain_step"),
            '{"answer": "fMRI was submitted; one visit was left out."}'])
        result = assistant.ask("What happened?")
        self.assertIn("Tools used: processing_log, explain_step", result["answer"])
        tail = json.loads(client.calls[1]["question"].split(": ", 1)[1])
        self.assertEqual(tail["file"], "<output>/logs/processing_log.md")
        self.assertTrue(all(not line.startswith(">") for line in tail["lines"]))
        self.assertIn("- left out: 1 x fmri: FAILED: no field map", tail["lines"])
        found = json.loads(client.calls[2]["question"].split(": ", 1)[1])
        self.assertEqual(found["matches"], 1)
        self.assertIn("Finish job", found["entries"][0][0])
        step = json.loads(client.calls[3]["question"].split(": ", 1)[1])
        self.assertEqual(step["step"], "fmri:denoise")
        self.assertIn("21 noise signals", json.dumps(step["notes"]))
        listing = json.loads(client.calls[4]["question"].split(": ", 1)[1])
        self.assertIn("dwi:mrtrix", [item["id"] for item in listing["steps"]])
        self.assertIn("explain_step", client.calls[0]["guide"])
        self.assertIn("error", assistant.call_tool("explain_step", {"step": "fmri:nothing"}))
        self.assertIn("error", assistant.call_tool("processing_log", {"lines": "many"}))

    def test_confirmed_proposal_is_written_to_the_processing_log(self):
        # The entry heading names the Slurm job when SLURM_JOB_ID is set; test outside any job.
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("SLURM_JOB_ID", None)
        assistant, _ = self.assistant([tool("cancel"), '{"answer": "Proposed."}'])
        with patch("unifiedneuroprep.scheduler.state_dir", return_value=self.output / "state"):
            (self.output / "state").mkdir()
            (self.output / "state/state.json").write_text("{}")
            proposal = assistant.ask("Cancel the jobs")["proposal"]
        assistant.execute_proposal(proposal["id"], True, executor=lambda item: {"exit_code": 0, "output": "ok"})
        text = plog.log_path(self.output).read_text()
        self.assertIn(f"Project assistant: info\n- assistant: {proposal['command']} confirmed by the user", text)
        self.assertIn("<output>/logs/assistant_log.jsonl", text)
        self.assertTrue((self.output / "logs/assistant_log.jsonl").is_file())
        self.assertFalse((self.output / "assistant_log.jsonl").exists())
        assistant, _ = self.assistant([tool("run"), '{"answer": "Proposed."}'])
        proposal = assistant.ask("Run")["proposal"]
        assistant.execute_proposal(proposal["id"], False)
        self.assertEqual(plog.log_path(self.output).read_text().count("confirmed by the user"), 1)


if __name__ == "__main__":
    unittest.main()

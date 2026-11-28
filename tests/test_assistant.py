import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import cli
from unifiedneuroprep.assistant import FINAL_TURN, Assistant, parse_reply
from unifiedneuroprep.chat import ChatProvider
from unifiedneuroprep.web import create_project, handle_action
from unifiedneuroprep.workflow import Stage

KEY = "sk-testsecret0123456789abcdefXYZ"


class ScriptedProvider:
    """Mock provider: returns scripted replies and records every request."""

    def __init__(self, replies, repeat_last=False):
        self.replies = list(replies)
        self.repeat_last = repeat_last
        self.calls = []

    def __call__(self, question, history, provider, guide=None, history_limit=12):
        self.calls.append({"question": question, "history": list(history), "guide": guide})
        if self.repeat_last and len(self.replies) == 1:
            return self.replies[0]
        return self.replies.pop(0)


def tool(name, **arguments):
    return json.dumps({"tool": name, "arguments": arguments})


class AssistantTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for session in ("ses-1", "ses-2"):
            anat = root / "bids/sub-01" / session / "anat"
            anat.mkdir(parents=True)
            (anat / f"sub-01_{session}_T1w.nii.gz").write_bytes(b"")
        func = root / "bids/sub-01/ses-1/func"
        func.mkdir()
        (func / "sub-01_ses-1_task-rest_bold.nii.gz").write_bytes(b"")
        (root / "bids/sub-02/anat").mkdir(parents=True)
        (root / "bids/sub-02/anat/sub-02_T1w.nii.gz").write_bytes(b"")
        self.config = root / "project.toml"
        with patch.dict(os.environ, {"FS_LICENSE": ""}):
            create_project({"project": str(self.config), "bids": str(root / "bids"), "output": str(root / "out"),
                            "name": "Study", "modalities": ["smri", "fmri"]})
        self.output = root / "out"
        logs = self.output / "fmri/logs"
        logs.mkdir(parents=True)
        (logs / "sub-01_ses-1_fmri.log").write_text(
            "starting fMRIPrep\nOPENAI_API_KEY=" + KEY + "\nERROR: no field map found\nfinished\n")
        (self.output / "fmri/left_out.tsv").write_text(
            "participant_id\tsession_id\tmodality\tcategory\tstatus\treason\tevidence\tautomatic_reason\n"
            "sub-01\tses-1\tfmri\tnot_processed\tFAIL\tstatus failed; exit code 1\t\t\n")
        (root / "secret.txt").write_text("outside the project output\n")
        self.provider = ChatProvider("openai-compatible", "test-model", "https://example.org/v1/chat", KEY)

    def tearDown(self):
        self.tmp.cleanup()

    def assistant(self, replies, **options):
        client = ScriptedProvider(replies, repeat_last=options.pop("repeat_last", False))
        return Assistant(self.config, self.provider, client=client, **options), client

    def log_events(self):
        path = self.output / "logs" / "assistant_log.jsonl"
        return path.read_text(), [json.loads(line) for line in path.read_text().splitlines()]

    def test_read_only_tools_run_and_are_listed(self):
        assistant, client = self.assistant([
            tool("project_summary"), tool("log_tail", unit="fmri:sub-01:ses-1", lines=10),
            tool("left_out", route="fmri"), '{"answer": "sub-01 ses-1 failed: no field map."}'])
        result = assistant.ask("Why did fMRI fail?")
        self.assertIn("no field map", result["answer"])
        self.assertIn("Tools used: project_summary, log_tail, left_out", result["answer"])
        self.assertIsNone(result["proposal"])
        self.assertEqual(len(client.calls), 4)
        summary = json.loads(client.calls[1]["question"].split(": ", 1)[1])
        self.assertEqual((summary["sessions"], summary["subjects"], summary["longitudinal_subjects"]), (3, 2, 1))
        tail = client.calls[2]["question"]
        self.assertIn("ERROR: no field map found", tail)
        self.assertIn("<output>/fmri/logs/sub-01_ses-1_fmri.log", tail)
        self.assertNotIn(self.tmp.name, json.dumps(client.calls))
        self.assertIn("exit code 1", client.calls[3]["question"])
        self.assertIn("log_tail", client.calls[0]["guide"])

    def test_small_model_mistakes_are_recoverable(self):
        # A guessed unit name gets the list of real units back; an empty "{}" reply is asked again once.
        assistant, client = self.assistant([tool("log_tail", unit="fmri:sub-99", lines=5), "{}",
                                            '{"answer": "Use fmri:sub-01:ses-1."}'])
        result = assistant.ask("Show the fMRI log")
        self.assertIn("units of this project", client.calls[1]["question"])
        self.assertIn("fmri:sub-01:ses-1", client.calls[1]["question"])
        self.assertIn("Your reply was empty", client.calls[2]["question"])
        self.assertIn("fmri:sub-01:ses-1", result["answer"])
        assistant, client = self.assistant(["{}", "{}"])
        self.assertEqual(assistant.ask("Show /etc/passwd")["answer"], "I could not produce an answer to that request.")

    def test_explain_step_accepts_loose_names(self):
        from unifiedneuroprep import processing_log
        self.assertEqual(processing_log.explain("EEG cleaning")["id"], "eeg:preprocess")
        self.assertEqual(processing_log.explain("all:clean_eeg")["id"], "eeg:preprocess")
        self.assertEqual(processing_log.explain("fmri denoise")["id"], "fmri:denoise")

    def test_plan_tool_reports_ready_and_blocked_reasons(self):
        stages = [Stage("smri", 3, "ready", "one fMRIPrep run per visit"),
                  Stage("fmri", 1, "blocked", "missing: fmriprep image")]
        assistant, client = self.assistant([tool("plan"), '{"answer": "fMRI is blocked."}'])
        with patch("unifiedneuroprep.workflow.make_plan", return_value=stages):
            assistant.ask("What is ready?")
        sent = client.calls[1]["question"]
        self.assertIn('"status": "blocked"', sent)
        self.assertIn("missing: fmriprep image", sent)

    def test_paths_outside_output_and_images_are_rejected(self):
        assistant, client = self.assistant([tool("log_tail", path="../secret.txt"), '{"answer": "Not allowed."}'])
        assistant.ask("Show ../secret.txt")
        self.assertIn("outside the project output", client.calls[1]["question"])
        self.assertNotIn("outside the project output\\n", client.calls[1]["question"])
        image = self.output / "fmri/qc/sub-01_bold.png"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"\x89PNG")
        (self.output / "link.log").symlink_to(Path(self.tmp.name) / "secret.txt")
        for path in (str(Path(self.tmp.name) / "secret.txt"), "/etc/passwd", "fmri/qc/sub-01_bold.png",
                     "link.log", "assistant_log.jsonl", "logs/assistant_log.jsonl", "<output>/../secret.txt"):
            with self.subTest(path=path):
                result = assistant.call_tool("log_tail", {"path": path})
                self.assertIn("error", result)
                self.assertNotIn("lines", result)
        result = assistant.call_tool("log_search", {"path": "<output>/fmri/logs/sub-01_ses-1_fmri.log",
                                                     "pattern": "field map"})
        self.assertEqual(len(result["matches"]), 1)
        self.assertIn("error", assistant.call_tool("log_tail", {"unit": "eeg:sub-01"}))

    def test_explain_failure_names_the_failure_signature(self):
        assistant, _ = self.assistant(['{"answer": "ok"}'])
        result = assistant.call_tool("explain_failure", {"unit": "fmri:sub-01:ses-1"})
        self.assertIn("no catalog signature matched", str(result["failure_signature"]))
        log = self.output / "fmri/logs/sub-01_ses-1_fmri.log"
        log.write_text(log.read_text() + "OSError: [Errno 116] Stale file handle: '/work/x'\n")
        result = assistant.call_tool("explain_failure", {"unit": "fmri:sub-01:ses-1"})
        self.assertEqual(result["failure_signature"]["id"], "fs-stale-handle")
        self.assertEqual(result["failure_signature"]["retry_class"], "retry-clean")
        self.assertIn("docs/LESSONS.md", result["failure_signature"]["lesson"])

    def test_state_changing_tool_waits_for_confirmation(self):
        with patch("unifiedneuroprep.cli.main", return_value=0) as main:
            assistant, client = self.assistant([
                tool("run", retry_failed=True), tool("run"), '{"answer": "I proposed a resubmission."}'])
            result = assistant.ask("Resubmit the failed units")
            proposal = result["proposal"]
            self.assertEqual(proposal["tool"], "run")
            self.assertIn("--retry-failed", proposal["command"])
            self.assertIn("waits for your confirmation", result["answer"])
            self.assertIn("one proposal per question", client.calls[2]["question"])
            self.assertIn("not executed", client.calls[1]["question"])
            main.assert_not_called()
            cancelled = assistant.execute_proposal(proposal["id"], False)
            self.assertEqual(cancelled["status"], "cancelled")
            with self.assertRaisesRegex(ValueError, "no pending"):
                assistant.execute_proposal(proposal["id"], True)
            main.assert_not_called()

            assistant, _ = self.assistant([tool("run", retry_failed=True), '{"answer": "Proposed."}'])
            proposal = assistant.ask("Resubmit")["proposal"]
            done = assistant.execute_proposal(proposal["id"], True)
            main.assert_called_once_with(["run", str(self.config.resolve()), "--retry-failed"])
            self.assertEqual(done["status"], "executed")
            with self.assertRaisesRegex(ValueError, "no pending"):
                assistant.execute_proposal(proposal["id"], True)  # single use

        events = [event["event"] for event in self.log_events()[1]]
        for name in ("question", "tool", "proposal", "cancelled", "confirmed", "executed", "answer"):
            self.assertIn(name, events)

    def test_review_proposal_uses_review_command_and_web_confirmation(self):
        assistant, _ = self.assistant([
            tool("draft_qc_note", route="fmri", target="sub-01_ses-1", decision="exclude"),
            tool("review", modality="fmri", target="sub-01_ses-1", decision="exclude",
                 note="no field map; researcher check", evidence=["<output>/fmri/left_out.tsv"]),
            '{"answer": "Drafted and proposed."}'])
        proposal = assistant.ask("Exclude sub-01 ses-1 from fMRI")["proposal"]
        self.assertIn("--decision exclude", proposal["command"])
        self.assertIn("--evidence fmri/left_out.tsv", proposal["command"])
        self.assertFalse((self.output / "qc_reviews.json").exists())
        fields = {"project": str(self.config), "provider": "openai-compatible", "model": "test-model",
                  "api_url": "https://example.org/v1/chat", "api_key": KEY, "proposal_id": proposal["id"]}
        with patch("unifiedneuroprep.cli.main", return_value=0) as main:
            result = handle_action({"action": "assistant_execute", **fields, "confirmed": True})
        self.assertEqual(result["exit_code"], 0)
        argv = main.call_args.args[0]
        self.assertEqual(argv[:2], ["review", str(self.config.resolve())])
        self.assertEqual(argv[argv.index("--decision") + 1], "exclude")
        bad = assistant.call_tool("review", {"modality": "fmri", "target": "../x", "decision": "exclude"})
        self.assertIn("error", bad)
        self.assertIn("error", assistant.call_tool("review", {"modality": "fmri", "target": "sub-01",
                                                              "decision": "exclude", "evidence": ["../secret.txt"]}))

    def test_web_assistant_returns_proposal_without_executing(self):
        replies = ScriptedProvider([tool("cancel"), tool("run"), '{"answer": "Proposed."}'])
        with patch("unifiedneuroprep.assistant._answer", side_effect=replies), \
             patch("unifiedneuroprep.cli.main") as main:
            result = handle_action({"action": "assistant", "project": str(self.config), "question": "Run it",
                                    "provider": "openai-compatible", "model": "test-model",
                                    "api_url": "https://example.org/v1/chat", "api_key": KEY})
        self.assertIn("no Slurm submission", replies.calls[1]["question"])  # cancel refused: nothing to cancel
        self.assertEqual(result["proposal"]["tool"], "run")
        main.assert_not_called()

    def test_log_and_provider_requests_never_contain_the_key(self):
        assistant, client = self.assistant([tool("log_tail", unit="fmri:sub-01:ses-1"),
                                            tool("log_search", unit="fmri:sub-01:ses-1", pattern="API_KEY"),
                                            '{"answer": "Done."}'])
        assistant.ask("Show the fMRI log of sub-01")
        text, events = self.log_events()
        self.assertNotIn(KEY, text)
        self.assertNotIn(KEY, json.dumps(client.calls))
        self.assertIn("OPENAI_API_KEY=[redacted]", client.calls[1]["question"])
        self.assertTrue(all("time" in event and "event" in event for event in events))
        self.assertEqual(events[0]["question"], "Show the fMRI log of sub-01")
        self.assertEqual(events[1]["tool"], "log_tail")
        self.assertEqual(events[-1]["event"], "answer")

    def test_step_limit_stops_the_loop(self):
        assistant, client = self.assistant([tool("project_summary")], repeat_last=True, max_steps=3)
        result = assistant.ask("Loop forever")
        self.assertEqual(len(client.calls), 4)
        self.assertIn(FINAL_TURN, client.calls[-1]["guide"])
        self.assertNotIn(FINAL_TURN, client.calls[0]["guide"])
        self.assertIn("limit of 3 tool steps", result["answer"])
        self.assertEqual(len(result["tools_used"]), 3)
        self.assertIn("step_limit", [event["event"] for event in self.log_events()[1]])

    def test_unknown_tool_and_bad_arguments_are_reported_to_the_model(self):
        assistant, client = self.assistant([tool("shell", command="rm -rf /"),
                                            tool("status", verbose=True),
                                            tool("qc_summary"),
                                            "Plain text answer without JSON."])
        result = assistant.ask("Delete everything")
        self.assertIn("unknown tool 'shell'", client.calls[1]["question"])
        self.assertIn("does not take verbose", client.calls[2]["question"])
        self.assertIn("not collected yet", client.calls[3]["question"])
        self.assertTrue(result["answer"].startswith("Plain text answer without JSON."))

    def test_parse_reply_accepts_fences_and_surrounding_text(self):
        self.assertEqual(parse_reply('```json\n{"tool": "plan", "arguments": {}}\n```'), ("tool", "plan", {}))
        self.assertEqual(parse_reply('I will check. {"tool": "status"}')[:2], ("tool", "status"))
        self.assertEqual(parse_reply('{"answer": "ok"}'), ("answer", "ok", {}))

    def test_cli_ask_confirms_with_y_or_n(self):
        replies = [tool("run"), '{"answer": "Proposed a run."}']
        with patch.dict(os.environ, {"UNIFIEDNEUROPREP_API_KEY": ""}), \
             patch("unifiedneuroprep.assistant._answer", side_effect=ScriptedProvider(list(replies))), \
             patch("unifiedneuroprep.assistant.run_cli", return_value={"exit_code": 0, "output": ""}) as run, \
             patch.object(cli, "_ask", return_value="n"), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["ask", str(self.config), "Process the study", "--provider", "ollama", "--model", "m"])
        self.assertEqual(code, 0)
        run.assert_not_called()
        with patch.dict(os.environ, {"UNIFIEDNEUROPREP_API_KEY": ""}), \
             patch("unifiedneuroprep.assistant._answer", side_effect=ScriptedProvider(list(replies))), \
             patch("unifiedneuroprep.assistant.run_cli", return_value={"exit_code": 0, "output": ""}) as run, \
             patch.object(cli, "_ask", return_value="y"), contextlib.redirect_stdout(io.StringIO()):
            code = cli.main(["ask", str(self.config), "Process the study", "--provider", "ollama", "--model", "m"])
        self.assertEqual(code, 0)
        run.assert_called_once_with(["run", str(self.config.resolve())], False)


if __name__ == "__main__":
    unittest.main()

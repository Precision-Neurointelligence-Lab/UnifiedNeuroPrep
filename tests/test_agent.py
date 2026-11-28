from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep.chat import ChatProvider, agent_decision
from unifiedneuroprep.web import handle_action
from unifiedneuroprep.workflow import Stage


class AgentTest(unittest.TestCase):
    def test_provider_can_choose_only_known_local_actions(self):
        provider = ChatProvider("ollama", "test", "http://127.0.0.1:11434/api/chat")
        with patch("unifiedneuroprep.chat._answer", return_value='{"action":"plan","answer":"Checking."}') as answer:
            self.assertEqual(agent_decision("Can you inspect the plan?", provider), ("plan", "Checking."))
        self.assertEqual(answer.call_args.args[1], [])
        self.assertIn("Choose one local workflow action", answer.call_args.kwargs["guide"])
        with patch("unifiedneuroprep.chat._answer", return_value='{"action":"shell","answer":"rm files"}'):
            with self.assertRaisesRegex(ValueError, "unsupported action"):
                agent_decision("do anything", provider)
        with patch("unifiedneuroprep.chat._answer", return_value='```json\n{"action":"qc","answer":"Review QC."}\n```'):
            self.assertEqual(agent_decision("Show QC", provider), ("qc", "Review QC."))
        with patch("unifiedneuroprep.chat._answer", return_value="not JSON"):
            with self.assertRaisesRegex(ValueError, "invalid action"):
                agent_decision("run", provider)

    def test_processing_proposal_does_not_start_processing(self):
        plan = {"name": "Toy", "sessions": 1,
                "stages": [{"modality": "eeg", "sessions": 1, "status": "ready", "reason": ""}]}
        with patch("unifiedneuroprep.web.provider_from_settings", return_value=object()), \
             patch("unifiedneuroprep.web.agent_decision", return_value=("run_all", "Run it.")), \
             patch("unifiedneuroprep.web.project_summary", return_value=plan), \
             patch("unifiedneuroprep.web.submit") as submit:
            result = handle_action({"action": "agent", "question": "Process the study",
                                    "project": "/tmp/toy.toml", "provider": "ollama", "model": "test"})
        self.assertTrue(result["requires_confirmation"])
        self.assertEqual(result["action"], "run_all")
        self.assertEqual(result["plan"], plan)
        submit.assert_not_called()

    def test_agent_does_not_offer_run_when_every_route_is_blocked(self):
        plan = {"name": "Toy", "sessions": 1,
                "stages": [{"modality": "smri", "sessions": 1, "status": "blocked", "reason": "missing image"}]}
        with patch("unifiedneuroprep.web.provider_from_settings", return_value=object()), \
             patch("unifiedneuroprep.web.agent_decision", return_value=("run_all", "Run it.")), \
             patch("unifiedneuroprep.web.project_summary", return_value=plan):
            result = handle_action({"action": "agent", "question": "Process the study",
                                    "project": "/tmp/toy.toml", "provider": "ollama", "model": "test"})
        self.assertEqual(result["action"], "plan")
        self.assertNotIn("requires_confirmation", result)

    def test_confirmed_agent_uses_existing_run_all_action(self):
        project = SimpleNamespace(bids=Path("/tmp/bids"), output=Path("/tmp/output"))
        with patch("unifiedneuroprep.web.load_project", return_value=project), \
             patch("unifiedneuroprep.web.load_extensions", return_value={}), \
             patch("unifiedneuroprep.web.discover", return_value=[object()]), \
             patch("unifiedneuroprep.web.make_plan", return_value=[Stage("eeg", 1, "ready", "")]), \
             patch("unifiedneuroprep.web.write_index"), \
             patch("unifiedneuroprep.web.submit") as submit, \
             patch("unifiedneuroprep.web.write_qc", return_value=(Path("/tmp/output/qc_summary.json"), {})), \
             patch("unifiedneuroprep.package.package_project", return_value=[Path("/tmp/output/packages/eeg.tar")]):
            with self.assertRaisesRegex(ValueError, "confirm"):
                handle_action({"action": "agent_execute", "proposed_action": "run_all",
                               "project": "/tmp/toy.toml"})
            submit.assert_not_called()
            result = handle_action({"action": "agent_execute", "proposed_action": "run_all",
                                    "project": "/tmp/toy.toml", "confirmed": True})
        submit.assert_called_once()
        self.assertEqual(result["result"]["attempted"], ["eeg"])
        self.assertIn("Review native reports", result["answer"])

    def test_confirmed_web_agent_starts_background_job_without_waiting_for_processing(self):
        project = SimpleNamespace(bids=Path("/tmp/bids"), output=Path("/tmp/output"))
        plan = {"name": "Toy", "sessions": 1,
                "stages": [{"modality": "eeg", "sessions": 1, "status": "ready", "reason": ""}]}
        with patch("unifiedneuroprep.web.load_project", return_value=project), \
             patch("unifiedneuroprep.web.project_summary", return_value=plan), \
             patch("unifiedneuroprep.web.start_job", return_value={"status": "running", "phase": "preparing"}) as start, \
             patch("unifiedneuroprep.web.submit") as submit:
            result = handle_action({"action": "agent_execute", "proposed_action": "run_all",
                                    "project": "/tmp/toy.toml", "confirmed": True, "background": True})
        self.assertEqual(result["job"]["status"], "running")
        start.assert_called_once()
        submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()

import io
import json
import unittest
from unittest.mock import patch

from unifiedneuroprep.chat import _answer, _request_parts, provider_from_settings


class ChatTest(unittest.TestCase):
    def test_only_user_question_and_public_guide_leave_the_machine(self):
        sent = {}

        def fake_urlopen(req, timeout):
            sent["url"] = req.full_url
            sent["payload"] = json.loads(req.data)
            return io.BytesIO(json.dumps({"choices": [
                {"message": {"content": "Use /plan locally."}}
            ]}).encode())

        with patch("unifiedneuroprep.chat.request.urlopen", side_effect=fake_urlopen):
            provider = provider_from_settings("openai-compatible", "test-model",
                                              "https://example.org/v1/chat/completions", "test-key")
            answer = _answer("What can the pipeline do?", [], provider)
        self.assertEqual(answer, "Use /plan locally.")
        self.assertEqual(sent["url"], "https://example.org/v1/chat/completions")
        self.assertEqual(sent["payload"]["messages"][-1],
                         {"role": "user", "content": "What can the pipeline do?"})
        self.assertIn("FLAIR/WMH (LST-AI)", sent["payload"]["messages"][0]["content"])
        self.assertNotIn("PET", sent["payload"]["messages"][0]["content"])
        self.assertNotIn("/home/", json.dumps(sent["payload"]))

    def test_api_key_cannot_be_sent_to_http(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            provider_from_settings("openai-compatible", "model", "http://example.org/v1/chat/completions", "key")

    def test_no_default_provider_and_local_ollama(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "select --provider"):
                provider_from_settings(None, "model", key="key")
            local = provider_from_settings("ollama", "local-model")
        self.assertEqual(local.url, "http://127.0.0.1:11434/api/chat")
        with patch.dict("os.environ", {}, clear=True):
            compatible = provider_from_settings(
                "openai-compatible", "local-model",
                "http://127.0.0.1:8080/v1/chat/completions")
        self.assertEqual(compatible.name, "openai-compatible")
        self.assertEqual(compatible.key, "")

    def test_provider_payloads_keep_project_status_local(self):
        for name in ("anthropic", "gemini", "ollama"):
            with self.subTest(provider=name):
                provider = provider_from_settings(name, "test-model", key="test-key")
                _, payload = _request_parts("How do I review QC?", [], provider)
                encoded = json.dumps(payload)
                self.assertIn("How do I review QC?", encoded)
                self.assertNotIn("/home/", encoded)
                self.assertNotIn("participant_id", encoded)
                self.assertNotIn("sessions.csv", encoded)

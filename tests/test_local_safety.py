"""Local-safety checks described in docs/THREAT_MODEL.md: workbench request origin, provider-bound redaction and
read-only modes of doctor and plan."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.assistant import Assistant
from unifiedneuroprep.doctor import run_doctor
from unifiedneuroprep.web import allowed_host, create_project, peer_uid, same_user

HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"


def row(local: str, remote: str, uid: int) -> str:
    return f"   0: {local} {remote} 01 00000000:00000000 00:00000000 00000000  {uid}        0 12345 1\n"


class WorkbenchOriginTest(unittest.TestCase):
    def test_host_header_must_name_the_loopback_workbench(self):
        self.assertTrue(allowed_host("127.0.0.1:8765", 8765))
        self.assertTrue(allowed_host("LOCALHOST:8765", 8765))
        for host in ("evil.example:8765", "127.0.0.1:9000", "", None, "0.0.0.0:8765"):
            self.assertFalse(allowed_host(host, 8765), host)

    def test_peer_uid_reads_the_connecting_socket_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            table = Path(tmp) / "tcp"
            # Server side (local 8765 -> client 40000) and client side (local 40000 -> 8765), plus an unrelated
            # outbound connection from the same port number to another host.
            table.write_text(HEADER + row("0100007F:223D", "0100007F:9C40", 1000)
                             + row("0100007F:9C40", "0100007F:223D", 2000)
                             + row("0A00000A:9C40", "0B00000A:223D", 3000))
            self.assertEqual(peer_uid(40000, 8765, str(table)), 2000)
            self.assertIsNone(peer_uid(40001, 8765, str(table)))
            self.assertIsNone(peer_uid(40000, 8765, str(Path(tmp) / "missing")))

    def test_same_user_refuses_only_a_known_other_account(self):
        with patch("unifiedneuroprep.web.peer_uid", return_value=os.getuid()):
            self.assertTrue(same_user(40000, 8765))
        with patch("unifiedneuroprep.web.peer_uid", return_value=os.getuid() + 1):
            self.assertFalse(same_user(40000, 8765))
        with patch("unifiedneuroprep.web.peer_uid", return_value=None):
            self.assertTrue(same_user(40000, 8765))


class ReadOnlyModesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "bids/sub-01/anat").mkdir(parents=True)
        (root / "bids/sub-01/anat/sub-01_T1w.nii.gz").write_bytes(b"")
        self.config = root / "project.toml"
        with patch.dict(os.environ, {"FS_LICENSE": ""}):
            create_project({"project": str(self.config), "bids": str(root / "bids"), "output": str(root / "out"),
                            "name": "Safety", "modalities": ["smri"]})
        self.output = root / "out"
        self.output.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_doctor_without_write_probe_creates_no_file(self):
        created = []
        real = tempfile.NamedTemporaryFile

        def spy(*args, **kwargs):
            created.append(kwargs.get("dir"))
            return real(*args, **kwargs)

        with patch("unifiedneuroprep.doctor.tempfile.NamedTemporaryFile", side_effect=spy):
            report = run_doctor(self.config, registry=False, write_probe=False)
        self.assertEqual(created, [])
        output = [check for check in report["checks"] if check["name"] == "Output"]
        self.assertEqual(output[0]["status"], "OK")

    def test_mcp_plan_leaves_tables_alone_and_assistant_plan_refreshes_them(self):
        Assistant(self.config, None, source="mcp").call_tool("plan", {})
        self.assertFalse((self.output / "smri/preflight.tsv").exists())
        Assistant(self.config, None).call_tool("plan", {})
        self.assertTrue((self.output / "smri/preflight.tsv").exists())

    def test_phenotype_tables_are_not_tool_inputs(self):
        for relative in ("metadata/sessions.csv", "metadata/phenotype/participants.tsv", "eeg/participants.json",
                         "metadata/phenotype/phenotype/scores.tsv"):
            path = self.output / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("participant_id\tage\nsub-01\t71\n")
            for source in ("assistant", "mcp"):
                result = Assistant(self.config, None, source=source).call_tool("log_tail", {"path": relative})
                self.assertIn("phenotype tables", result.get("error", ""), (relative, source))
        (self.output / "logs").mkdir(exist_ok=True)
        (self.output / "logs/status_report.txt").write_text("all complete\n")
        self.assertEqual(Assistant(self.config, None).call_tool("log_tail", {"path": "logs/status_report.txt"})
                         ["lines"], ["all complete"])

    def test_provider_text_hides_the_home_folder(self):
        assistant = Assistant(self.config, None)
        home = Path("/home/someone")
        with patch("unifiedneuroprep.assistant.Path.home", return_value=home):
            text = assistant._for_provider(f"image {home}/images/fmriprep.sif, output {assistant.output}/x.log")
        self.assertEqual(text, "image ~/images/fmriprep.sif, output <output>/x.log")
        with patch("unifiedneuroprep.assistant.Path.home", return_value=Path("/")):
            self.assertEqual(assistant._for_provider("/data/a"), "/data/a")


if __name__ == "__main__":
    unittest.main()

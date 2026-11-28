import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import assistant as assistant_module
from unifiedneuroprep import cli
from unifiedneuroprep.assistant import READ_TOOLS
from unifiedneuroprep.mcp import LEGACY_VERSIONS, MODERN_VERSION, McpServer, serve
from unifiedneuroprep.web import create_project

KEY = "sk-testsecret0123456789abcdefXYZ"
REPO = Path(__file__).resolve().parents[1]
MODERN_META = {"io.modelcontextprotocol/protocolVersion": MODERN_VERSION,
               "io.modelcontextprotocol/clientInfo": {"name": "test-client", "version": "1"}}


def make_project(root: Path, name: str) -> Path:
    for session in ("ses-1", "ses-2"):
        anat = root / "bids/sub-01" / session / "anat"
        anat.mkdir(parents=True)
        (anat / f"sub-01_{session}_T1w.nii.gz").write_bytes(b"")
    func = root / "bids/sub-01/ses-1/func"
    func.mkdir()
    (func / "sub-01_ses-1_task-rest_bold.nii.gz").write_bytes(b"")
    (root / "bids/sub-02/anat").mkdir(parents=True)
    (root / "bids/sub-02/anat/sub-02_T1w.nii.gz").write_bytes(b"")
    config = root / "project.toml"
    with patch.dict(os.environ, {"FS_LICENSE": ""}):
        create_project({"project": str(config), "bids": str(root / "bids"), "output": str(root / "out"),
                        "name": name, "modalities": ["smri", "fmri"]})
    logs = root / "out/fmri/logs"
    logs.mkdir(parents=True)
    (logs / "sub-01_ses-1_fmri.log").write_text(
        "starting fMRIPrep\nOPENAI_API_KEY=" + KEY + "\nERROR: no field map found\nfinished\n")
    (root / "out/fmri/left_out.tsv").write_text(
        "participant_id\tsession_id\tmodality\tcategory\tstatus\treason\tevidence\tautomatic_reason\n"
        "sub-01\tses-1\tfmri\tnot_processed\tFAIL\tstatus failed; exit code 1\t\t\n")
    (root / "secret.txt").write_text("outside the project output\n")
    return config


class McpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = make_project(self.root / "a", "Study")
        self.output = self.root / "a/out"
        self.server = McpServer([self.config], REPO)
        self.next_id = 0

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, method, params=None, server=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        reply = (server or self.server).handle(message)
        self.assertEqual(reply["id"], self.next_id)
        return reply

    def call(self, tool_name, server=None, **arguments):
        reply = self.request("tools/call", {"name": tool_name, "arguments": arguments}, server)
        self.assertIn("result", reply, reply)
        return reply["result"]

    def log_events(self, output=None):
        path = (output or self.output) / "logs/assistant_log.jsonl"
        return path.read_text(), [json.loads(line) for line in path.read_text().splitlines()]

    def test_legacy_initialize_handshake(self):
        reply = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "test-client", "version": "1.0"}})
        result = reply["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(result["serverInfo"]["name"], "unifiedneuroprep")
        self.assertIn("propose_action", result["instructions"])
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        unknown = self.request("initialize", {"protocolVersion": "1999-01-01", "capabilities": {}})
        self.assertEqual(unknown["result"]["protocolVersion"], LEGACY_VERSIONS[0])
        self.assertEqual(self.request("ping")["result"], {})
        self.assertEqual(self.request("resources/list")["error"]["code"], -32601)
        _, events = self.log_events()
        self.assertEqual(events[0]["event"], "mcp_connect")
        self.assertEqual((events[0]["source"], events[0]["client"]), ("mcp", "test-client 1.0"))

    def test_modern_requests_and_version_errors(self):
        discover = self.request("server/discover", {"_meta": MODERN_META})["result"]
        self.assertEqual(discover["resultType"], "complete")
        self.assertEqual(discover["supportedVersions"], [MODERN_VERSION])
        self.assertEqual(discover["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "unifiedneuroprep")
        listed = self.request("tools/list", {"_meta": MODERN_META})["result"]
        self.assertEqual(listed["resultType"], "complete")
        bad = self.request("tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}})
        self.assertEqual(bad["error"]["code"], -32022)
        self.assertEqual(bad["error"]["data"]["requested"], "1900-01-01")
        self.assertIn(MODERN_VERSION, bad["error"]["data"]["supported"])

    def test_tools_list_matches_the_assistant_read_tools(self):
        tools = {tool["name"]: tool for tool in self.request("tools/list")["result"]["tools"]}
        self.assertEqual(set(tools), {"list_projects", "propose_action", *READ_TOOLS})
        for name in ("run", "cancel", "review"):
            self.assertNotIn(name, tools)
        for tool in tools.values():
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertFalse(tool["annotations"]["destructiveHint"])
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertFalse(tool["inputSchema"]["additionalProperties"])
        self.assertEqual(tools["log_search"]["inputSchema"]["properties"]["limit"]["type"], "integer")
        self.assertEqual(tools["status"]["inputSchema"]["properties"]["project"]["enum"], ["Study"])
        self.assertNotIn("required", tools["status"]["inputSchema"])
        self.assertEqual(tools["propose_action"]["inputSchema"]["required"], ["action"])

    def test_tool_call_on_a_project_redacts_and_logs(self):
        summary = self.call("project_summary")
        self.assertFalse(summary["isError"])
        data = summary["structuredContent"]
        self.assertEqual((data["sessions"], data["subjects"], data["longitudinal_subjects"]), (3, 2, 1))
        self.assertEqual(json.loads(summary["content"][0]["text"]), data)
        tail = self.call("log_tail", unit="fmri:sub-01:ses-1", lines=10)
        text = tail["content"][0]["text"]
        self.assertIn("ERROR: no field map found", text)
        self.assertIn("<output>/fmri/logs/sub-01_ses-1_fmri.log", text)
        self.assertNotIn(KEY, text)
        self.assertNotIn(str(self.output), text)
        left = self.call("left_out", route="fmri")["structuredContent"]
        self.assertEqual(left["fmri"]["left_out_total"], 1)
        step = self.call("explain_step", step="fmri:denoise")
        self.assertFalse(step["isError"])
        raw, events = self.log_events()
        self.assertNotIn(KEY, raw)
        tools = [event for event in events if event["event"] == "tool"]
        self.assertEqual([event["tool"] for event in tools],
                         ["project_summary", "log_tail", "left_out", "explain_step"])
        self.assertTrue(all(event["source"] == "mcp" and event["session"] == self.server.session
                            for event in tools))
        self.assertNotIn("provider", tools[0])

    def test_out_of_project_reads_are_refused(self):
        for path in ("../secret.txt", str(self.root / "a/secret.txt"), "/etc/passwd", "<output>/../secret.txt"):
            result = self.call("log_tail", path=path)
            self.assertTrue(result["isError"], path)
            self.assertIn("outside the project output", result["content"][0]["text"])
            self.assertNotIn("structuredContent", result)
        image = self.output / "fmri/figure.png"
        image.write_bytes(b"\x89PNG")
        self.assertIn("only text logs", self.call("log_search", path="fmri/figure.png",
                                                    pattern="x")["content"][0]["text"])
        self.assertTrue(self.call("log_tail", path="logs/assistant_log.jsonl")["isError"])
        _, events = self.log_events()
        self.assertTrue(any(event.get("summary", "").startswith("error: path is outside") for event in events))

    def test_no_state_changing_command_is_executed(self):
        pending = dict(assistant_module._PROPOSALS)
        with patch.object(subprocess, "run") as run, patch.object(subprocess, "Popen") as popen, \
                patch.object(assistant_module, "run_cli") as run_cli, patch.object(cli, "main") as main:
            proposed = self.call("propose_action", action="retry")
            data = proposed["structuredContent"]
            self.assertEqual(data["command"], f"./run.sh run {self.config.resolve()} --retry-failed")
            self.assertIn("not executed", data["status"])
            review = self.call("propose_action", action="review", modality="fmri", target="sub-01_ses-1",
                               decision="exclude", note="no field map")["structuredContent"]
            self.assertIn("--decision exclude", review["command"])
            cancel = self.call("propose_action", action="cancel")
            self.assertTrue(cancel["isError"])  # nothing submitted, so nothing to cancel
            for name in ("run", "cancel", "review"):
                reply = self.request("tools/call", {"name": name, "arguments": {}})
                self.assertEqual(reply["error"]["code"], -32602)
                self.assertIn("propose_action", reply["error"]["message"])
            self.assertTrue(self.call("propose_action", action="delete")["isError"])
            for mock in (run, popen, run_cli, main):
                mock.assert_not_called()
        self.assertEqual(assistant_module._PROPOSALS, pending)  # nothing waits for a confirmation either
        self.assertFalse((self.output / "qc_reviews.json").exists())
        _, events = self.log_events()
        proposals = [event for event in events if event.get("tool") == "propose_action"]
        self.assertEqual(proposals[0]["executed"], False)
        self.assertEqual(proposals[0]["arguments"], {"action": "retry"})
        self.assertFalse(any(event["event"] in ("proposal", "confirmed", "executed") for event in events))

    def test_project_argument_chooses_among_projects(self):
        second = make_project(self.root / "b", "Study")
        server = McpServer([self.config, second], REPO)
        self.assertEqual(list(server.projects), ["Study", "Study-2"])
        tools = {tool["name"]: tool for tool in self.request("tools/list", server=server)["result"]["tools"]}
        self.assertEqual(tools["status"]["inputSchema"]["required"], ["project"])
        missing = self.call("status", server=server)
        self.assertTrue(missing["isError"])
        self.assertIn("several projects", missing["content"][0]["text"])
        self.assertFalse(self.call("status", server=server, project="Study-2")["isError"])
        self.assertFalse(self.call("status", server=server, project=str(second))["isError"])
        self.assertTrue(self.call("status", server=server, project="other")["isError"])
        listed = self.call("list_projects", server=server)["structuredContent"]["projects"]
        self.assertEqual([item["config"] for item in listed], [str(self.config.resolve()), str(second.resolve())])
        _, second_events = self.log_events(self.root / "b/out")
        self.assertEqual([event["tool"] for event in second_events if event["event"] == "tool"],
                         ["status", "status", "status", "status", "list_projects"])  # unresolved -> all logs

    def test_dataset_catalog_is_read_only_and_works_without_projects(self):
        server = McpServer([], REPO)
        counts = REPO / "website/dataset-counts.js"
        before = counts.stat().st_mtime_ns
        result = self.call("dataset_catalog", server=server)
        if not counts.is_file():
            self.skipTest("no website catalog in this installation")
        data = result["structuredContent"]
        self.assertGreater(data["datasets"], 0)
        self.assertTrue(all("name" in item for item in data["list"]))
        name = data["list"][0]["name"]
        match = self.call("dataset_catalog", server=server, name=name.lower())["structuredContent"]
        self.assertEqual(match["matches"][0]["name"], name)
        self.assertEqual(counts.stat().st_mtime_ns, before)
        self.assertTrue(self.call("status", server=server)["isError"])

    def test_catalog_parser_reads_literals_only(self):
        from unifiedneuroprep.catalog import parse_assignment
        text = ("// note\nwindow.X = [ { name: 'A\\'s', subjects: 3, children: [1, 2], },\n"
                "  { \"name\": \"B\", ok: true, none: null } ];\nwindow.f = function () { return 1 + 2; };\n")
        self.assertEqual(parse_assignment(text, "X"),
                         [{"name": "A's", "subjects": 3, "children": [1, 2]}, {"name": "B", "ok": True, "none": None}])
        with self.assertRaises(ValueError):
            parse_assignment("window.X = [alert(1)];", "X")

    def test_protocol_errors(self):
        self.assertEqual(self.server.handle([{"jsonrpc": "2.0", "id": 1, "method": "ping"}])["error"]["code"], -32600)
        self.assertEqual(self.request("tools/call", {"name": "nope"})["error"]["code"], -32602)
        self.assertEqual(self.request("tools/call", {"name": "status", "arguments": []})["error"]["code"], -32602)
        bad_argument = self.call("status", extra=1)
        self.assertTrue(bad_argument["isError"])
        out = io.BytesIO()
        serve(self.server, io.BytesIO(b"not json\n\n" + json.dumps(
            {"jsonrpc": "2.0", "id": 7, "method": "ping"}).encode() + b"\n"), out)
        replies = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1], {"jsonrpc": "2.0", "id": 7, "result": {}})

    def test_stdio_subprocess_exchange(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "subprocess-test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "status", "arguments": {}}},
        ]
        environment = {**os.environ, "PYTHONPATH": str(REPO / "src"), "UNIFIEDNEUROPREP_HOME": str(REPO)}
        done = subprocess.run([sys.executable, "-m", "unifiedneuroprep.cli", "mcp", str(self.config)],
                              input="".join(json.dumps(item) + "\n" for item in messages), capture_output=True,
                              text=True, timeout=60, env=environment)
        self.assertEqual(done.returncode, 0, done.stderr)
        replies = [json.loads(line) for line in done.stdout.splitlines()]
        self.assertEqual([reply["id"] for reply in replies], [1, 2, 3])
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-11-25")
        self.assertIn("propose_action", [tool["name"] for tool in replies[1]["result"]["tools"]])
        self.assertFalse(replies[2]["result"]["isError"])
        self.assertIn("read-only server", done.stderr)


if __name__ == "__main__":
    unittest.main()

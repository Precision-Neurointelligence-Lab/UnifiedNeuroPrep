"""MCP contract: tool names, versions, tiers, input schemas and result shapes match tests/contracts/mcp_contract.json,
and no tool writes project files (other than the audit log) or starts a job.

A deliberate change: raise the tool's version in src/unifiedneuroprep/data/stability.toml, then run
    UNIFIEDNEUROPREP_UPDATE_CONTRACT=1 PYTHONPATH=src python3 -m unittest tests.test_mcp_contract
from the repository folder. The update refuses to write when a tool's schema or result shape changed without a new
version.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import assistant as assistant_module
from unifiedneuroprep.mcp import CONTRACT_KEY, CONTRACT_VERSION, SERVER_INFO, McpServer
from unifiedneuroprep.stability import entries
from unifiedneuroprep.web import create_project

SNAPSHOT = Path(__file__).resolve().parent / "contracts" / "mcp_contract.json"
UPDATE = os.environ.get("UNIFIEDNEUROPREP_UPDATE_CONTRACT") == "1"
UNIT = "fmri:sub-01:ses-1"
# One representative call per tool on the fixture project below.
CALLS = {
    "list_projects": {}, "project_summary": {}, "plan": {}, "status": {}, "qc_summary": {}, "left_out": {},
    "log_tail": {"unit": UNIT, "lines": 5}, "log_search": {"unit": UNIT, "pattern": "error"},
    "explain_failure": {"unit": UNIT}, "processing_log": {}, "explain_step": {"step": "fmri:denoise"},
    "doctor": {}, "draft_qc_note": {"route": "fmri", "target": "sub-01_ses-1"}, "dataset_catalog": {},
    "propose_action": {"action": "retry"},
}
DOCTOR_REPORT = {"project": "x", "summary": {"OK": 1, "WARN": 1, "FAIL": 0, "INFO": 0}, "exit_code": 0,
                 "checks": [{"name": "Python", "status": "OK", "detail": "3.12", "fix": ""},
                            {"name": "Runtime", "status": "WARN", "detail": "none found", "fix": "install one"}]}
JOB_COMMANDS = {"sbatch", "scancel", "srun", "salloc", "scontrol"}
CONTAINER_ACTIONS = {"run", "exec", "build", "pull", "create", "start", "shell", "instance"}


def shape(value):
    """Keys and JSON value types, recursively; a list keeps each distinct item shape once, in order."""
    if isinstance(value, dict):
        return {key: shape(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        shapes = []
        for item in value:
            item_shape = shape(item)
            if item_shape not in shapes:
                shapes.append(item_shape)
        return shapes
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if value is None:
        return "null"
    return type(value).__name__


def make_fixture(root: Path) -> tuple[Path, Path]:
    """A fixed project (2 subjects, 3 visits) with records of an earlier run, and a repo with a tiny catalog."""
    for session in ("ses-1", "ses-2"):
        anat = root / "bids/sub-01" / session / "anat"
        anat.mkdir(parents=True)
        (anat / f"sub-01_{session}_T1w.nii.gz").write_bytes(b"")
    (root / "bids/sub-01/ses-1/func").mkdir()
    (root / "bids/sub-01/ses-1/func/sub-01_ses-1_task-rest_bold.nii.gz").write_bytes(b"")
    (root / "bids/sub-02/anat").mkdir(parents=True)
    (root / "bids/sub-02/anat/sub-02_T1w.nii.gz").write_bytes(b"")
    (root / "bids/dataset_description.json").write_text('{"Name": "Contract", "BIDSVersion": "1.9.0"}\n')
    config = root / "project.toml"
    with patch.dict(os.environ, {"FS_LICENSE": ""}):
        create_project({"project": str(config), "bids": str(root / "bids"), "output": str(root / "out"),
                        "name": "Contract", "modalities": ["smri", "fmri"]})
    out = root / "out"
    (out / "fmri/logs").mkdir(parents=True)
    (out / "fmri/qc").mkdir()
    (out / "logs").mkdir()
    (out / "fmri/logs/sub-01_ses-1_fmri.log").write_text("starting fMRIPrep\nERROR: no field map found\nfinished\n")
    (out / "fmri/qc/sub-01_ses-1_fmri.json").write_text(json.dumps(
        {"status": "failed", "exit_code": 1, "log": "fmri/logs/sub-01_ses-1_fmri.log"}))
    (out / "fmri/left_out.tsv").write_text(
        "participant_id\tsession_id\tmodality\tcategory\tstatus\treason\tevidence\tautomatic_reason\n"
        "sub-01\tses-1\tfmri\tnot_processed\tFAIL\tstatus failed; exit code 1\t\t\n")
    (out / "fmri/preflight.tsv").write_text(
        "level\tcode\tparticipant_id\tsession_id\tpath\tdetail\n"
        "WARN\tno_fieldmap\tsub-01\tses-1\t\tno field map for the BOLD run\n")
    (out / "qc_summary.json").write_text(json.dumps({"note": "review before use", "routes": [
        {"modality": "fmri", "attention": "review", "run_records": [{"file": "fmri/qc/sub-01_ses-1_fmri.json"}],
         "review_flag_counts": {"mean_fd": 1}, "review_items": ["sub-01_ses-1: mean FD above 0.5 mm"],
         "native_html_reports": 1, "latest_decisions": {}}]}))
    (out / "logs/processing_log.md").write_text(
        "# Processing log\n\n## 2026-01-01 10:00 Inventory of the input: done\n- 3 visits of 2 subjects\n\n"
        "## 2026-01-01 10:05 fMRI 1 fMRIPrep: failed\n- 1 visit failed (no field map)\n")
    (out / ".unifiedneuroprep").mkdir()
    (out / ".unifiedneuroprep/active_job.json").write_text(json.dumps(
        {"id": "job1", "status": "running", "phase": "fmri", "started_at": "2026-01-01T10:00:00+00:00",
         "updated_at": "2026-01-01T10:05:00+00:00", "attempted": ["fmri"]}))
    repo = root / "repo"
    (repo / "website").mkdir(parents=True)
    (repo / "website/dataset-counts.js").write_text(
        "window.UNP_DATASET_COUNTS = [\n  { name: 'Study A', subjects: 10, about: 'adults' },\n"
        "  { name: 'Study B', subjects: 5, about: 'two sites', children: [{ name: 'B1' }, { name: 'B2' }] },\n];\n")
    (repo / "website/dataset-details.js").write_text(
        "window.UNP_DATASET_DETAILS = { 'Study A': { category: 'aging', longitudinal: true } };\n")
    return config, repo


def file_state(root: Path) -> dict[str, str]:
    state = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() or path.is_symlink():
            state[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return state


def fake_run(calls):
    def run(cmd, *args, **kwargs):
        calls.append([str(part) for part in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)])
        return subprocess.CompletedProcess(cmd, 0, stdout="" if kwargs.get("text") else b"",
                                           stderr="" if kwargs.get("text") else b"")
    return run


def job_like(command: list[str]) -> bool:
    name = Path(command[0]).name if command else ""
    return name in JOB_COMMANDS or (name in ("docker", "apptainer", "singularity") and len(command) > 1
                                    and command[1] in CONTAINER_ACTIONS)


class McpContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config, self.repo = make_fixture(self.root)
        self.server = McpServer([self.config], self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def rpc(self, method, params=None):
        reply = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
        self.assertIn("result", reply, reply)
        return reply["result"]

    def call(self, name):
        result = self.rpc("tools/call", {"name": name, "arguments": CALLS[name]})
        self.assertFalse(result["isError"], (name, result["content"][0]["text"][:500]))
        return result["structuredContent"]

    def current(self) -> dict:
        tools = self.rpc("tools/list")["tools"]
        self.assertEqual([tool["name"] for tool in tools], self.server.tool_names())
        self.assertEqual(set(CALLS), set(self.server.tool_names()), "add a representative call for a new tool")
        with patch("unifiedneuroprep.doctor.run_doctor", return_value=DOCTOR_REPORT), \
                patch.object(subprocess, "run", side_effect=fake_run([])):
            results = {tool["name"]: self.call(tool["name"]) for tool in tools}
        return {
            "contract_version": CONTRACT_VERSION,
            "server": SERVER_INFO["name"],
            "tools": {tool["name"]: {
                "version": tool["_meta"][CONTRACT_KEY]["version"],
                "tier": tool["_meta"][CONTRACT_KEY]["tier"],
                "description": tool["description"],
                "inputSchema": tool["inputSchema"],
                "annotations": tool["annotations"],
                "resultShape": shape(results[tool["name"]]),
            } for tool in tools},
        }

    def test_contract_matches_the_snapshot(self):
        current = self.current()
        if UPDATE:
            old = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.is_file() else {"tools": {}}
            unbumped = [name for name, tool in current["tools"].items() if name in old["tools"]
                        and tool["version"] == old["tools"][name]["version"]
                        and (tool["inputSchema"], tool["resultShape"]) != (old["tools"][name]["inputSchema"],
                                                                          old["tools"][name]["resultShape"])]
            if unbumped:
                self.fail("raise version in stability.toml before updating the snapshot: " + ", ".join(unbumped))
            SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
            SNAPSHOT.write_text(json.dumps(current, indent=1, sort_keys=True) + "\n")
        self.assertTrue(SNAPSHOT.is_file(), "no snapshot; see the module docstring")
        expected = json.loads(SNAPSHOT.read_text())
        hint = ("MCP contract changed. If deliberate: raise the tool version in src/unifiedneuroprep/data/"
                "stability.toml and update the snapshot (see tests/test_mcp_contract.py docstring).")
        self.assertEqual(sorted(current["tools"]), sorted(expected["tools"]), hint)
        for name, tool in current["tools"].items():
            self.assertEqual(tool, expected["tools"][name], f"{name}: {hint}")
        self.assertEqual(current["contract_version"], expected["contract_version"], hint)

    def test_contract_metadata_is_published(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.assertEqual(init["_meta"][CONTRACT_KEY]["version"], CONTRACT_VERSION)
        meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
        discover = self.rpc("server/discover", {"_meta": meta})
        self.assertEqual(discover["_meta"][CONTRACT_KEY]["version"], CONTRACT_VERSION)
        tiers = entries("mcp")
        for tool in self.rpc("tools/list")["tools"]:
            contract = tool["_meta"][CONTRACT_KEY]
            self.assertEqual(contract, {"version": tiers[tool["name"]]["version"], "tier": tiers[tool["name"]]["tier"]})
            self.assertEqual(tool["description"].startswith("[experimental] "), contract["tier"] == "experimental")

    def test_no_tool_writes_files_or_starts_jobs(self):
        state_dir = self.root / "out/.unifiedneuroprep/slurm"
        state_dir.mkdir(parents=True)
        (state_dir / "state.json").write_text(json.dumps(
            {"version": 1, "project_file": str(self.config), "round": 0, "units": {}, "arrays": [], "finish": []}))
        before = file_state(self.root)
        pending = dict(assistant_module._PROPOSALS)
        calls: list[list[str]] = []
        arguments = {**CALLS, "propose_action": {"action": "cancel"}}
        with patch.object(subprocess, "run", side_effect=fake_run(calls)), \
                patch.object(subprocess, "Popen", side_effect=AssertionError("Popen from an MCP tool")), \
                patch.object(subprocess, "call", side_effect=AssertionError("call from an MCP tool")), \
                patch.object(subprocess, "check_call", side_effect=AssertionError("check_call from an MCP tool")), \
                patch.object(subprocess, "check_output", side_effect=AssertionError("check_output from an MCP tool")), \
                patch.object(os, "system", side_effect=AssertionError("os.system from an MCP tool")), \
                patch.object(assistant_module, "run_cli", side_effect=AssertionError("CLI from an MCP tool")):
            results = {}
            for name in self.server.tool_names():
                result = self.rpc("tools/call", {"name": name, "arguments": arguments[name]})
                self.assertFalse(result["isError"], (name, result["content"][0]["text"][:500]))
                results[name] = result["structuredContent"]
        self.assertEqual([command for command in calls if job_like(command)], [])
        after = file_state(self.root)
        changed = sorted(key for key in set(before) | set(after) if before.get(key) != after.get(key))
        self.assertEqual(changed, ["out/logs/assistant_log.jsonl"])  # the audit log is the only write
        self.assertEqual(assistant_module._PROPOSALS, pending)
        self.assertIn("squeue", [Path(command[0]).name for command in calls])  # status queried the queue only
        self.assertEqual(results["status"]["local_job"]["status"], "interrupted")  # reported, but the job file is unchanged
        self.assertEqual(json.loads((self.root / "out/.unifiedneuroprep/active_job.json").read_text())["status"],
                         "running")


if __name__ == "__main__":
    unittest.main()

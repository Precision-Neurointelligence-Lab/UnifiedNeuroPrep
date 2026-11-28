"""Read-only MCP (Model Context Protocol) server over stdio: ./run.sh mcp [project.toml ...].

Local MCP clients (Claude Code, Claude Desktop, Cursor, Codex, ...) start this process and exchange
newline-delimited JSON-RPC 2.0 messages on stdin/stdout; nothing else is written to stdout (diagnostics
go to stderr). Implemented with the standard library only.

Protocol: dual-era, as described in MCP revision 2026-07-28 (versioning, "Backward Compatibility"):
- modern requests carry _meta["io.modelcontextprotocol/protocolVersion"] = "2026-07-28" and are served
  statelessly (server/discover, tools/list, tools/call, ping; results carry resultType "complete");
- legacy clients open with initialize (revisions 2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05), then
  notifications/initialized, tools/list and tools/call.

Tools: the project assistant's read-only tools (assistant.READ_TOOLS, the same functions), list_projects, and
propose_action, which only returns the exact CLI command for the user to run; run, retry, cancel and review are
never executed by this server. Every tools/call (and each client connection) is appended to
<output>/logs/assistant_log.jsonl with source "mcp", with the assistant's secret redaction. Tools write no other
file (the plan is computed without refreshing preflight.tsv / left_out.tsv) and start no job.

Contract: initialize and server/discover carry _meta["unifiedneuroprep/contract"] = {"version": <contract>}; every
tool in tools/list carries _meta["unifiedneuroprep/contract"] = {"version": <int>, "tier": "stable"|"experimental"}
from data/stability.toml. tests/test_mcp_contract.py snapshots names, versions, input schemas and result shapes.
"""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import secrets
import sys
from typing import IO

from . import __version__
from .assistant import ACTION_TOOLS, READ_TOOLS, Assistant, redact_secrets
from .stability import entries as stability_entries, mcp_contract

MODERN_VERSION = "2026-07-28"
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT = "io.modelcontextprotocol/clientInfo"
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = (-32700, -32600, -32601, -32602,
                                                                                    -32603)
UNSUPPORTED_VERSION = -32022
MAX_LINE = 1024 * 1024
MAX_RESULT_CHARS = 200000
SERVER_INFO = {"name": "unifiedneuroprep", "title": "UnifiedNeuroPrep (read-only)", "version": __version__}
CONTRACT_KEY = "unifiedneuroprep/contract"
CONTRACT_VERSION = mcp_contract()  # raised for a breaking change of a stable tool (docs/STABILITY.md)
CONTRACT_META = {CONTRACT_KEY: {"version": CONTRACT_VERSION, "tiers": "docs/STABILITY.md"}}
INSTRUCTIONS = (
    "Read-only access to local UnifiedNeuroPrep projects: inventory, plan, processing status, QC summary, left-out "
    "units, logs and the processing log of each configured project, plus the public dataset catalog. Paths are "
    "shown as <output>/... (project output) and <bids>/... (raw input). Nothing here changes a project: "
    "propose_action only returns the exact command, and the user decides whether to run it in a terminal. A "
    "researcher, not the model, decides whether data are used or excluded. With several projects, pass project.")
INTEGER_ARGS = {"limit", "lines"}
EXTRA_TOOLS = {
    "list_projects": ("The projects this server was started with: name, project.toml path and routes.", {}),
    "propose_action": (
        "Return the exact ./run.sh command for a state-changing action (run, retry, cancel or review) so the user "
        "can run it in a terminal. Nothing is executed or recorded by this tool.",
        {"action": "run, retry (run --retry-failed), cancel, or review",
         "modality": "review: route", "target": "review: sub-<label>[_ses-<label>] or all",
         "decision": "review: accept, rerun or exclude", "note": "review: reason text",
         "evidence": "review: optional list of files relative to <output>"}),
}
TITLES = {"project_summary": "Project inventory summary", "plan": "Processing plan", "status": "Processing status",
          "qc_summary": "QC summary", "left_out": "Left-out units", "log_tail": "Log or text file tail",
          "log_search": "Search logs", "explain_failure": "Explain a failure",
          "processing_log": "Processing log", "explain_step": "Explain a processing step",
          "draft_qc_note": "Draft a QC note", "dataset_catalog": "Dataset catalog",
          "list_projects": "Configured projects", "propose_action": "Propose a command (not executed)"}


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: object = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


class McpServer:
    """One stdio connection. handle() takes one decoded JSON-RPC message and returns the reply or None."""

    def __init__(self, configs: list[Path] | tuple[Path, ...] = (), repo: Path | None = None):
        if repo is None:
            repo = Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2]))
        self.repo = Path(repo).resolve()
        self.projects: dict[str, Assistant] = {}
        for config in configs:
            assistant = Assistant(Path(config), None, self.repo, source="mcp")
            base = assistant.project.name or assistant.config.stem
            key, number = base, 1
            while key in self.projects:  # two configs with the same study name: name-2, name-3, ...
                number += 1
                key = f"{base}-{number}"
            self.projects[key] = assistant
        self.session = secrets.token_hex(6)
        self.client = ""
        self.legacy_version = ""

    # ------------------------------------------------ tool table

    def tool_names(self) -> list[str]:
        return ["list_projects", *READ_TOOLS, "propose_action"]

    def tools(self) -> list[dict]:
        tools = []
        tiers = stability_entries("mcp")
        for name in self.tool_names():
            contract = tiers[name]  # every tool has a tier and version (tests/test_stability.py)
            text, arguments = EXTRA_TOOLS[name] if name in EXTRA_TOOLS else READ_TOOLS[name]
            properties, required = {}, []
            for key, description in arguments.items():
                if key in INTEGER_ARGS:
                    properties[key] = {"type": "integer", "minimum": 1, "description": description}
                elif key == "evidence":
                    properties[key] = {"type": "array", "items": {"type": "string"}, "description": description}
                elif key == "action":
                    properties[key] = {"type": "string", "enum": ["run", "retry", "cancel", "review"],
                                       "description": description}
                    required.append(key)
                else:
                    properties[key] = {"type": "string", "description": description}
            if name not in ("list_projects", "dataset_catalog", "explain_step"):
                properties["project"] = {"type": "string", "description": "project name from list_projects" + (
                    "" if len(self.projects) > 1 else " (optional with one project)")}
                if self.projects:
                    properties["project"]["enum"] = list(self.projects)
                if len(self.projects) > 1:
                    required.append("project")
            schema = {"type": "object", "properties": properties, "additionalProperties": False}
            if required:
                schema["required"] = required
            if contract["tier"] == "experimental":
                text = "[experimental] " + text
            tools.append({"name": name, "title": TITLES.get(name, name), "description": text, "inputSchema": schema,
                          "annotations": {"title": TITLES.get(name, name), "readOnlyHint": True,
                                          "destructiveHint": False, "idempotentHint": True,
                                          "openWorldHint": False},
                          "_meta": {CONTRACT_KEY: {"version": int(contract["version"]), "tier": contract["tier"]}}})
        return tools

    # ------------------------------------------------ projects and log

    def _project(self, value: object) -> Assistant:
        if not self.projects:
            raise ValueError("this server was started without a project; start it with ./run.sh mcp "
                             "<project.toml> [more project.toml ...]")
        if value in (None, ""):
            if len(self.projects) == 1:
                return next(iter(self.projects.values()))
            raise ValueError("several projects are configured; pass project, one of: " + ", ".join(self.projects))
        if isinstance(value, str):
            if value in self.projects:
                return self.projects[value]
            with contextlib.suppress(OSError):
                path = Path(value).expanduser().resolve()
                for assistant in self.projects.values():
                    if assistant.config == path:
                        return assistant
        raise ValueError(f"unknown project {value!r}; configured: " + ", ".join(self.projects))

    def _log(self, targets: list[Assistant], event: str, **fields) -> None:
        for assistant in targets:
            with contextlib.suppress(OSError):
                assistant.log(event, session=self.session, client=self.client, **fields)

    # ------------------------------------------------ dispatch

    def handle(self, message: object) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(message.get("id") if isinstance(message, dict) else None, INVALID_REQUEST,
                          "expected one JSON-RPC 2.0 object per line (batches are not supported)")
        method = message.get("method")
        if not isinstance(method, str):
            return None  # a response or junk from the client; this server sends no requests
        is_request = "id" in message
        request_id = message.get("id")
        if is_request and (isinstance(request_id, bool) or not isinstance(request_id, (str, int))):
            return _error(None, INVALID_REQUEST, "id must be a string or an integer")
        params = message.get("params", {})
        try:
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            modern = META_VERSION in meta
            if modern and meta[META_VERSION] != MODERN_VERSION:
                raise RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version",
                               {"supported": [MODERN_VERSION, *LEGACY_VERSIONS], "requested": meta[META_VERSION]})
            if not is_request:
                return None  # notifications/initialized, notifications/cancelled, ...: nothing to answer
            result = self._dispatch(method, params, meta, modern)
            if modern:
                result = {"resultType": "complete", **result}
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except RpcError as exc:
            return _error(request_id, exc.code, exc.message, exc.data) if is_request else None
        except Exception as exc:  # noqa: BLE001 - the server must answer and keep running
            print(f"unifiedneuroprep mcp: {type(exc).__name__}: {exc}", file=sys.stderr)
            return _error(request_id, INTERNAL_ERROR, "internal error; see the server's stderr") \
                if is_request else None

    def _dispatch(self, method: str, params: dict, meta: dict, modern: bool) -> dict:
        if method == "initialize":
            requested = params.get("protocolVersion")
            if not isinstance(requested, str):
                raise RpcError(INVALID_PARAMS, "initialize needs protocolVersion")
            self.legacy_version = requested if requested in LEGACY_VERSIONS else LEGACY_VERSIONS[0]
            self._connected(params.get("clientInfo"), self.legacy_version)
            return {"protocolVersion": self.legacy_version, "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS, "_meta": CONTRACT_META}
        if method == "server/discover":
            self._connected(meta.get(META_CLIENT), MODERN_VERSION)
            return {"supportedVersions": [MODERN_VERSION], "capabilities": {"tools": {}},
                    "_meta": {"io.modelcontextprotocol/serverInfo": SERVER_INFO, **CONTRACT_META},
                    "instructions": INSTRUCTIONS}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self.tools()}
        if method == "tools/call":
            return self._call(params, meta if modern else {})
        raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def _connected(self, info: object, version: str) -> None:
        if isinstance(info, dict):
            self.client = str(info.get("name", ""))[:80] + (f" {str(info.get('version', ''))[:40]}"
                                                             if info.get("version") else "")
        self._log(list(self.projects.values()), "mcp_connect", protocol_version=version)

    def _call(self, params: dict, meta: dict) -> dict:
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in self.tool_names():
            if isinstance(name, str) and name in ACTION_TOOLS:
                raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}; state-changing actions are not available "
                                               "over MCP (use propose_action for the command)")
            raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise RpcError(INVALID_PARAMS, "arguments must be an object")
        if meta.get(META_CLIENT) and not self.client:
            self._connected(meta[META_CLIENT], MODERN_VERSION)
        arguments = dict(arguments)
        project_arg = arguments.pop("project", None)
        targets = list(self.projects.values())
        assistant = None
        try:
            if name in ("dataset_catalog", "explain_step", "list_projects") and project_arg in (None, ""):
                result = self._global_tool(name, arguments)
            else:
                assistant = self._project(project_arg)
                targets = [assistant]
                result = self._project_tool(assistant, name, arguments)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            result = {"error": str(exc)[:500]}
        # Same redaction as the assistant, applied to every string so the result stays valid JSON; a proposed
        # command keeps its real project.toml path so that the user can run it.
        clean = assistant._for_provider if assistant and name != "propose_action" else redact_secrets
        result = _map_strings(json.loads(json.dumps(result, ensure_ascii=False, default=str)), clean)
        text = json.dumps(result, ensure_ascii=False)
        extra = {"command": result["command"], "executed": False} if result.get("command") else {}
        self._log(targets, "tool", tool=name, arguments={"project": project_arg, **arguments} if project_arg
                  else arguments, summary=Assistant._summary(result), **extra)
        is_error = "error" in result
        reply: dict = {"content": [{"type": "text", "text": text[:MAX_RESULT_CHARS] + (
            " ... [truncated]" if len(text) > MAX_RESULT_CHARS else "")}], "isError": is_error}
        if not is_error and len(text) <= MAX_RESULT_CHARS:
            reply["structuredContent"] = result
        return reply

    def _global_tool(self, name: str, arguments: dict) -> dict:
        allowed = set(EXTRA_TOOLS.get(name, READ_TOOLS.get(name, ("", {})))[1])
        unexpected = sorted(set(arguments) - allowed)
        if unexpected:
            return {"error": f"{name} does not take {', '.join(unexpected)}; arguments: "
                             + (", ".join(sorted(allowed)) or "none")}
        if name == "list_projects":
            return {"projects": [{"project": key, "config": str(item.config), "name": item.project.name,
                                  "routes": list(item.project.modalities)} for key, item in self.projects.items()],
                    "note": "pass project=<project> to the project tools" if self.projects else
                            "no project configured; start the server with ./run.sh mcp <project.toml>"}
        if self.projects:  # same code path as the assistant (first project only supplies the repo)
            return next(iter(self.projects.values())).call_tool(name, arguments)
        if name == "dataset_catalog":
            from .catalog import dataset_catalog
            return dataset_catalog(self.repo, **arguments)
        from .processing_log import explain, step_list
        step = arguments.get("step", "")
        if not step:
            return {"steps": step_list(), "note": "ask again with step=<route>:<key>"}
        found = explain(str(step))
        return {"step": found["id"], "title": found["title"], "parts": found["parts"], "notes": found["notes"]}

    def _project_tool(self, assistant: Assistant, name: str, arguments: dict) -> dict:
        if name == "list_projects":
            return self._global_tool(name, arguments)
        if name != "propose_action":
            return assistant.call_tool(name, arguments, self.session, allow_proposal=False)
        arguments = dict(arguments)
        allowed = set(EXTRA_TOOLS["propose_action"][1])
        unexpected = sorted(set(arguments) - allowed)
        if unexpected:
            raise ValueError(f"propose_action does not take {', '.join(unexpected)}")
        action = arguments.pop("action", "")
        if action in ("run", "retry"):
            if set(arguments):
                raise ValueError(f"{action} takes no other arguments")
            tool, values = "run", {"retry_failed": action == "retry"}
        elif action == "cancel":
            if set(arguments):
                raise ValueError("cancel takes no other arguments")
            tool, values = "cancel", {}
        elif action == "review":
            tool, values = "review", arguments
        else:
            raise ValueError("action must be run, retry, cancel or review")
        argv, summary = assistant.command_for(tool, values)  # validates; stores and runs nothing
        return {"command": Assistant.command_text(argv), "run_from": str(self.repo), "summary": summary,
                "status": "not executed: the user decides whether to run this command in a terminal "
                          "(from the UnifiedNeuroPrep folder)"}


def _map_strings(value: object, function) -> object:
    if isinstance(value, str):
        return function(value)
    if isinstance(value, list):
        return [_map_strings(item, function) for item in value]
    if isinstance(value, dict):
        return {key: _map_strings(item, function) for key, item in value.items()}
    return value


def _error(request_id: object, code: int, message: str, data: object = None) -> dict:
    error: dict = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


def serve(server: McpServer, stdin: IO[bytes], stdout: IO[bytes]) -> int:
    """Read one JSON-RPC message per line until end of input; write one reply per request line."""
    while True:
        line = stdin.readline(MAX_LINE + 1)
        if not line:
            return 0
        if len(line) > MAX_LINE:
            while line and not line.endswith(b"\n"):  # skip the rest of an oversized line
                line = stdin.readline(MAX_LINE)
            reply = _error(None, INVALID_REQUEST, "message too large")
        elif not line.strip():
            continue
        else:
            try:
                message = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                reply = _error(None, PARSE_ERROR, "Parse error")
            else:
                with contextlib.redirect_stdout(sys.stderr):  # tool code must never write to the protocol stream
                    reply = server.handle(message)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n")
            stdout.flush()


def serve_stdio(configs: list[Path], repo: Path | None = None) -> int:
    """./run.sh mcp [project.toml ...]: serve until the client closes stdin."""
    try:
        server = McpServer(configs, repo)
    except (OSError, ValueError) as exc:
        print(f"unifiedneuroprep mcp: {exc}", file=sys.stderr)
        return 2
    print(f"unifiedneuroprep mcp: read-only server on stdio, {len(server.projects)} project(s): "
          + (", ".join(server.projects) or "none"), file=sys.stderr)
    with contextlib.suppress(KeyboardInterrupt, BrokenPipeError):
        return serve(server, sys.stdin.buffer, sys.stdout.buffer)
    return 0

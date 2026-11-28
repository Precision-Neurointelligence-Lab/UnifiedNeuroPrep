"""Project assistant: a provider-neutral JSON tool loop over one project's local records.

The model answers with one JSON object per turn: {"tool": name, "arguments": {...}} or {"answer": text}.
Read-only tools run at once and return bounded, redacted summaries. State-changing tools (run, cancel,
review) only create a proposal holding the exact CLI command; it runs after the user confirms it (web
[Confirm] or the CLI y/N prompt), through the same CLI entry point a person would use. Every step is
appended to <output>/logs/assistant_log.jsonl (a confirmed proposal also gets one line in the plain-language
<output>/logs/processing_log.md); API keys are never logged or sent in tool results, and image
files are never read by a tool (QC figures go to a model only through the explicit image-selection flow).
"""
from __future__ import annotations

from collections import Counter
import contextlib
import csv
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import threading
import time
from typing import Callable

from .chat import PUBLIC_GUIDE, ChatProvider, _answer
from .project import Project, load_project

MAX_STEPS = 6  # tool calls per question; one more provider call may only answer
HISTORY_TURNS = 12  # earlier conversation messages kept (6 question/answer pairs)
RESULT_CHARS = 12000  # one tool result sent to the provider
LOCAL_RESULT_CHARS = 5000  # smaller for local models (Ollama), which read long prompts slowly on CPU
LOG_LINES, MAX_LOG_LINES = 60, 200
LOG_WINDOW = 256 * 1024  # bytes read from the end of a log
SEARCH_WINDOW = 8 * 1024 * 1024
PROPOSAL_TTL = 3600.0
TEXT_SUFFIXES = (".log", ".txt", ".out", ".err", ".json", ".tsv", ".csv", ".md")
LOG_NAME = "assistant_log.jsonl"
_SECRET_PATTERNS = (
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{30,}|"
                r"gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,})"), "[redacted]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\1 [redacted]"),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:API_KEY|APIKEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*)(\s*[=:]\s*)(\S+)"),
     r"\1\2[redacted]"),
)

ToolResult = dict


def assistant_log_path(output: Path) -> Path:
    """<output>/logs/assistant_log.jsonl (older outputs kept it in <output>/; new lines go to logs/)."""
    from .processing_log import logs_dir
    return logs_dir(output) / LOG_NAME
_PROPOSALS: dict[str, dict] = {}
_PROPOSAL_LOCK = threading.Lock()
_LOG_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def redact_secrets(text: str, keys: tuple[str, ...] = ()) -> str:
    for key in keys:
        if key and len(key) >= 4:
            text = text.replace(key, "[redacted]")
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


# ---------------------------------------------------------------- tool table

READ_TOOLS = {
    "project_summary": ("Inventory counts: sessions, subjects, cross/long visit structure, visits per modality.", {}),
    "plan": ("Routes ready/skip/blocked with reasons and left-out counts (runs the pre-flight like ./run.sh plan).", {}),
    "status": ("Processing status: Slurm units per route and job ids (./run.sh status), the local workbench job, "
               "and local run records per route.", {}),
    "qc_summary": ("The collected QC index qc_summary.json: attention, flag counts, review items, latest decisions.",
                   {"route": "optional route name", "limit": "review items per route (default 20, max 100)"}),
    "left_out": ("Visits a route did not process with their reasons (left_out.tsv) and pre-flight findings "
                 "(preflight.tsv).", {"route": "optional route name", "limit": "rows (default 30, max 200)"}),
    "log_tail": ("Last lines of one unit's newest log, or of one text file under the output.",
                 {"unit": "<route>:sub-<label>[:ses-<label>]", "path": "file relative to <output>",
                  "lines": "default 60, max 200"}),
    "log_search": ("Lines containing a text (case-insensitive) in one unit's logs or one text file under the output.",
                   {"unit": "<route>:sub-<label>[:ses-<label>]", "path": "file relative to <output>",
                    "pattern": "plain text", "limit": "matches (default 30, max 100)"}),
    "explain_failure": ("Run records, Slurm attempts, left-out reason, last error lines and the matching failure "
                        "signature (cause, fix, retry class, lesson) of one unit.",
                        {"unit": "<route>:sub-<label>[:ses-<label>]"}),
    "processing_log": ("The plain-language processing log (<output>/logs/processing_log.md): what ran when, with "
                       "counts; the last entries, or the entries containing a text. Step notes are left out (use "
                       "explain_step).", {"pattern": "optional plain text", "lines": "default 60, max 200",
                                          "limit": "matching entries (default 20, max 60)"}),
    "explain_step": ("The plain-language notes of one processing step: why it is there, what it does, output, "
                     "what changes in the signal, main limitation. Without a step: the list of steps.",
                     {"step": "<route>:<key> or key, e.g. fmri:denoise, dwi:mrtrix, all:finish"}),
    "doctor": ("Read-only install self-check for this project (as ./run.sh doctor): Python, container runtime, "
               "images, FreeSurfer license, CPU, memory, disk, Slurm, input and output folders; OK/WARN/FAIL with "
               "a fix hint each.", {}),
    "draft_qc_note": ("Draft a QC note for one target from local QC evidence (text only; nothing is recorded).",
                      {"route": "route name", "target": "sub-<label>[_ses-<label>] or all",
                       "decision": "optional accept, rerun or exclude"}),
    "dataset_catalog": ("The public dataset catalog of this repository (website/dataset-counts.js and "
                        "dataset-details.js): totals and one line per dataset, or the details of the datasets whose "
                        "name matches.", {"name": "optional dataset name or part of it",
                                          "limit": "datasets (default 100, max 200)"}),
}
ACTION_TOOLS = {
    "run": ("PROPOSE ./run.sh run (process ready routes; on Slurm submit job arrays). Needs user confirmation.",
            {"retry_failed": "true to also resubmit units left out after a data or workflow error (Slurm)"}),
    "cancel": ("PROPOSE ./run.sh cancel (cancel this project's queued and running Slurm jobs). Needs confirmation.",
               {}),
    "review": ("PROPOSE ./run.sh review to record a researcher decision (exclude, or accept = keep). Needs "
               "confirmation.", {"modality": "route", "target": "sub-<label>[_ses-<label>] or all",
                                 "decision": "accept, rerun or exclude", "note": "reason text",
                                 "evidence": "optional list of files relative to <output>"}),
}
TOOLS = {**READ_TOOLS, **ACTION_TOOLS}


def _tool_lines() -> str:
    lines = []
    for name, (text, args) in TOOLS.items():
        shown = ", ".join(f"{key}: {value}" for key, value in args.items()) or "none"
        lines.append(f"- {name} ({'read-only' if name in READ_TOOLS else 'state-changing'}): {text} "
                     f"Arguments: {shown}.")
    return "\n".join(lines)


ASSISTANT_GUIDE = (
    "You are the UnifiedNeuroPrep project assistant. Answer in the user's language. You can inspect one local "
    "project with the tools below. Reply with exactly ONE JSON object and nothing else, either\n"
    '{"tool": "<name>", "arguments": {...}}  to use a tool, or\n'
    '{"answer": "<text>"}  for your final answer.\n'
    f"At most {MAX_STEPS} tool calls per question. Tool results come back as messages starting with TOOL RESULT. "
    "Base project facts only on tool results; never invent completed processing, QC results or file contents. "
    "Paths appear as <output>/... (project output) and <bids>/... (raw input). "
    "State-changing tools never execute directly: they create a proposal with the exact command, and only the "
    "user can confirm it. Propose at most one action per question, only when the user asked for it, and say "
    "that it waits for confirmation. You cannot run shell commands, write files, or view images; to review QC "
    "figures, tell the user to select them in the workbench image review. A researcher, not you, decides "
    "whether data are used or excluded: draft notes and recommendations, and cite the evidence path. For what "
    "happened to the project and when, start with processing_log; to explain a processing step in plain words, "
    "use explain_step and keep its wording.\n"
    "Tools:\n" + _tool_lines() + "\n" + PUBLIC_GUIDE)
FINAL_TURN = "\nNo more tool calls are allowed for this question: reply now with {\"answer\": \"...\"}."


def parse_reply(raw: str) -> tuple[str, object, dict]:
    """("tool", name, arguments) or ("answer", text, {}). A reply that is not a JSON object is the answer."""
    text = raw.strip()
    fence = re.fullmatch(r"```[A-Za-z]*\s*\n?(.*?)\n?```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    data = None
    with contextlib.suppress(ValueError):
        data = json.loads(text)
    if not isinstance(data, dict) and "{" in text:
        with contextlib.suppress(ValueError):
            data, _ = json.JSONDecoder().raw_decode(text[text.index("{"):])
    if isinstance(data, dict) and "tool" in data:
        arguments = data.get("arguments", {})
        return "tool", data["tool"], arguments if isinstance(arguments, dict) else {"_invalid": arguments}
    if isinstance(data, dict) and isinstance(data.get("answer"), str):
        return "answer", data["answer"].strip(), {}
    return "answer", raw.strip(), {}


def _limit(value: object, default: int, maximum: int) -> int:
    if value in (None, ""):
        return default
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isdigit():
        raise ValueError("limit and lines must be positive whole numbers")
    return max(1, min(int(value), maximum))


def _read_tsv(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


# ---------------------------------------------------------------- assistant

class Assistant:
    """One project's assistant. ask() runs the bounded tool loop; proposals wait for execute_proposal()."""

    def __init__(self, config: Path, provider: ChatProvider | None, repo: Path | None = None,
                 max_steps: int = MAX_STEPS, client: Callable[..., str] | None = None, source: str = "assistant"):
        self.config = Path(config).expanduser().resolve()
        self.project: Project = load_project(self.config)
        self.output = self.project.output.resolve()
        self.bids = self.project.bids.resolve()
        self.provider = provider  # None: tools only (MCP server); ask() needs a provider
        self.source = source  # who called: "assistant" (ask/workbench) or "mcp"
        # MCP: tools must not write project files (only the audit log): the plan is computed without refreshing
        # preflight.tsv / left_out.tsv, doctor does not create a probe file, status does not rewrite the job file.
        self.read_only = source == "mcp"
        self.max_steps = max_steps
        self.client = client or _answer
        if repo is None:
            repo = Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()
        self.repo = repo

    # ------------------------------------------------ redaction and log

    def _keys(self) -> tuple[str, ...]:
        return (self.provider.key,) if self.provider and self.provider.key else ()

    def _for_provider(self, text: str) -> str:
        """Tool results as sent to the provider: local root paths shortened, secrets removed."""
        roots = [(str(self.output), "<output>"), (str(self.bids), "<bids>"), (str(self.config), "<project.toml>")]
        with contextlib.suppress(RuntimeError, KeyError):
            home = Path.home()
            if len(home.parts) >= 3:  # e.g. /home/<user>; never a bare / or a one-level folder
                roots.append((str(home), "~"))
        for path, label in sorted(roots, key=lambda item: -len(item[0])):
            text = text.replace(path, label)
        return redact_secrets(text, self._keys())

    def log(self, event: str, **fields) -> None:
        entry = {"time": _now(), "event": event, "source": self.source}
        if self.provider:
            entry.update(provider=self.provider.name, model=self.provider.model)
        entry.update(fields)
        line = redact_secrets(json.dumps(entry, ensure_ascii=False, default=str), self._keys())
        path = assistant_log_path(self.output)
        with _LOG_LOCK:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")

    # ------------------------------------------------ loop

    def ask(self, question: str, history: list[dict] | None = None) -> dict:
        if self.provider is None:
            raise ValueError("select an AI provider to ask questions")
        if not isinstance(question, str) or not 0 < len(question.strip()) <= 4000:
            raise ValueError("enter a question under 4000 characters")
        question = question.strip()
        turns = [{"role": turn["role"], "content": turn["content"][:4000]} for turn in (history or [])
                 if isinstance(turn, dict) and turn.get("role") in ("user", "assistant")
                 and isinstance(turn.get("content"), str)][-HISTORY_TURNS:]
        session = secrets.token_hex(6)
        self.log("question", session=session, question=question)
        current, used, proposal, answer, retried = question, [], None, "", False
        for step in range(self.max_steps + 1):
            final = step == self.max_steps
            raw = self.client(current, turns, self.provider,
                              guide=ASSISTANT_GUIDE + (FINAL_TURN if final else ""),
                              history_limit=HISTORY_TURNS + 2 * self.max_steps + 2)
            kind, value, arguments = parse_reply(raw)
            if kind == "answer" and str(value).strip() in ("", "{}", "[]") and not final and not retried:
                # Small local models sometimes reply with an empty object; remind them of the format once.
                retried = True
                turns += [{"role": "user", "content": current}, {"role": "assistant", "content": str(value)}]
                current = ('Your reply was empty. Reply with ONE JSON object: either {"tool": <name>, "arguments": '
                           '{...}} or {"answer": "<text for the user>"}. If the request is not allowed, say so in '
                           'the answer.')
                continue
            if kind == "answer":
                answer = str(value).strip() or "(empty answer)"
                if answer in ("{}", "[]"):
                    answer = "I could not produce an answer to that request."
                break
            if final:
                answer = (f"I reached the limit of {self.max_steps} tool steps for one question before a final "
                          "answer. The tool results are listed below; ask a narrower question to continue.")
                self.log("step_limit", session=session, steps=step)
                break
            name = value if isinstance(value, str) else repr(value)
            result = self.call_tool(name, arguments, session, allow_proposal=proposal is None)
            if "proposal" in result:
                proposal = result.pop("proposal")
            summary = self._summary(result)
            used.append({"tool": name, "arguments": arguments, "summary": summary})
            self.log("tool", session=session, step=step + 1, tool=name, arguments=arguments, summary=summary,
                     proposal_id=result.get("proposal_id"))
            sent = json.dumps(result, ensure_ascii=False, default=str)
            limit = LOCAL_RESULT_CHARS if self.provider.name == "ollama" else RESULT_CHARS
            if len(sent) > limit:
                sent = sent[:limit] + " ... [truncated]"
            turns += [{"role": "user", "content": current},
                      {"role": "assistant", "content": json.dumps({"tool": name, "arguments": arguments},
                                                                  ensure_ascii=False, default=str)}]
            current = self._for_provider(f"TOOL RESULT ({name}): {sent}")
        if used:
            answer += "\n\nTools used: " + ", ".join(dict.fromkeys(item["tool"] for item in used))
        public = None
        if proposal:
            public = {key: proposal[key] for key in ("id", "tool", "command", "summary")}
            answer += f"\nProposed command (waits for your confirmation): {proposal['command']}"
        self.log("answer", session=session, answer=answer, proposal_id=public["id"] if public else None)
        return {"answer": answer, "tools_used": used, "proposal": public, "session": session}

    @staticmethod
    def _summary(result: dict) -> str:
        if "error" in result:
            return "error: " + str(result["error"])[:280]
        if result.get("proposal_id"):
            return "proposal: " + str(result.get("command", ""))[:280]
        return json.dumps(result, ensure_ascii=False, default=str)[:300]

    def call_tool(self, name: str, arguments: dict, session: str = "", allow_proposal: bool = True) -> ToolResult:
        if name not in TOOLS:
            return {"error": f"unknown tool {name!r}; available tools: " + ", ".join(TOOLS)}
        allowed = set(TOOLS[name][1])
        unexpected = sorted(set(arguments) - allowed)
        if unexpected:
            return {"error": f"{name} does not take {', '.join(unexpected)}; arguments: "
                             + (", ".join(sorted(allowed)) or "none")}
        if name in ACTION_TOOLS and not allow_proposal:
            return {"error": "one proposal per question is already waiting for the user's confirmation"}
        try:
            if name in ACTION_TOOLS:
                proposal = self.propose(name, arguments, session)
                return {"proposal_id": proposal["id"], "command": self._for_provider(proposal["command"]),
                        "status": "proposed; not executed; waits for the user's confirmation",
                        "proposal": proposal}
            return getattr(self, "tool_" + name)(**arguments)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            return {"error": str(exc)[:500]}

    # ------------------------------------------------ path checks

    def output_file(self, value: object) -> Path:
        """A text file under the project output (never outside it, never an image)."""
        if not isinstance(value, str) or not value.strip() or len(value) > 500 or "\x00" in value:
            raise ValueError("path must be a file relative to <output>")
        text = value.strip()
        if text == "<output>" or text.startswith("<output>/"):
            text = text.removeprefix("<output>").lstrip("/")
        candidate = Path(text).expanduser()
        path = (candidate if candidate.is_absolute() else self.output / candidate).resolve()
        if self.output not in path.parents:
            raise ValueError("path is outside the project output; only files under <output> can be read")
        if not path.name.lower().endswith(TEXT_SUFFIXES):
            raise ValueError("only text logs and tables can be read (" + ", ".join(TEXT_SUFFIXES) +
                             "); images are never sent by a tool")
        if path.name == LOG_NAME:
            raise ValueError("the assistant log is not a tool input")
        if self._phenotype_table(path):
            raise ValueError("phenotype tables (sex, diagnosis, age and other participant data) are never sent by a "
                             "tool; project_summary gives the visit and subject counts")
        if not path.is_file():
            raise ValueError(f"no such file under <output>: {text}")
        return path

    def _phenotype_table(self, path: Path) -> bool:
        """The inventory with phenotype columns, copied phenotype files, BIDS participants tables, the configured
        phenotype file."""
        relative = path.relative_to(self.output)
        configured = self.project.phenotype.resolve() if self.project.phenotype else None
        return (relative == Path("metadata/sessions.csv") or relative.parts[:2] == ("metadata", "phenotype")
                or "phenotype" in relative.parts[:-1] or path.name.lower().startswith("participants.")
                or path == configured)

    def _unit(self, text: object):
        from .scheduler import Unit
        if not isinstance(text, str):
            raise ValueError("unit must be <route>:sub-<label>[:ses-<label>]")
        unit = Unit.parse(text.strip())
        if unit.route not in self.project.modalities:
            raise ValueError(f"route {unit.route} is not in this project ({', '.join(self.project.modalities)})")
        return unit

    def _unit_logs(self, unit) -> list[Path]:
        from .scheduler import load_state
        logs = self.output / unit.route / "logs"
        if not unit.subject:
            pattern = "*.log"
        elif unit.route == "dwi" and not unit.session:
            pattern = f"{unit.subject}_*.log"
        else:
            pattern = f"{unit.tag}_*.log"
        found = [path for path in logs.glob(pattern) if path.is_file()]
        for attempt in load_state(self.project).get("units", {}).get(unit.id, {}).get("attempts", []):
            with contextlib.suppress(ValueError):
                found.append(self.output_file(str(attempt.get("log", ""))))
        unique = {path.resolve() for path in found if self.output in path.resolve().parents}
        return sorted(unique, key=lambda path: path.stat().st_mtime, reverse=True)

    def _files(self, unit: object, path: object) -> list[Path]:
        if bool(unit) == bool(path):
            raise ValueError("give either unit or path")
        if path:
            return [self.output_file(path)]
        files = self._unit_logs(self._unit(unit))
        if not files:
            known = self.known_units()
            raise ValueError(f"no logs found for {unit}" + (f"; units of this project: {', '.join(known[:25])}"
                                                             if known else "; this project has no unit logs yet"))
        return files

    def known_units(self) -> list[str]:
        """Unit names this project has records for (scheduler state, run records, left-out rows)."""
        from .scheduler import load_state
        names = set(load_state(self.project).get("units", {}))
        for route in self.project.modalities:
            for record in (self.output / route / "qc").glob("*.json"):
                stem = record.stem
                if stem.endswith("_" + route):
                    names.add(f"{route}:" + stem[:-len(route) - 1].replace("_ses-", ":ses-"))
            for row in _read_tsv(self.output / route / "left_out.tsv"):
                if row.get("participant_id"):
                    names.add(":".join(x for x in (route, row["participant_id"], row.get("session_id", "")) if x))
        return sorted(names)

    def _rel(self, path: Path | str) -> str:
        path = Path(path)
        with contextlib.suppress(ValueError):
            return "<output>/" + str(path.resolve().relative_to(self.output))
        return str(path)

    @staticmethod
    def _tail(path: Path, lines: int) -> list[str]:
        size = path.stat().st_size
        with path.open("rb") as stream:
            stream.seek(max(0, size - LOG_WINDOW))
            text = stream.read().decode("utf-8", errors="replace")
        return [line[:500] for line in text.splitlines()[-lines:]]

    # ------------------------------------------------ read-only tools

    def _rows(self):
        from .extensions import load_extensions
        from .inventory import discover
        return discover(self.bids, load_extensions(self.repo))

    def tool_project_summary(self) -> ToolResult:
        rows = self._rows()
        subjects = Counter(row.participant_id for row in rows)
        return {"project": self.project.name, "modalities": list(self.project.modalities),
                "sessions": len(rows), "subjects": len(subjects),
                "longitudinal_subjects": sum(1 for count in subjects.values() if count > 1),
                "cross_sectional_subjects": sum(1 for count in subjects.values() if count == 1),
                "max_visits_per_subject": max(subjects.values(), default=0),
                "visits_with": {name: sum(1 for row in rows if getattr(row, name))
                                for name in ("smri", "fmri", "dwi", "eeg", "flair")},
                "fmri_task": self.project.fmri_task,
                "index": "<output>/metadata/sessions.csv (written by ./run.sh inventory)"}

    def tool_plan(self) -> ToolResult:
        from .workflow import make_plan
        stages = make_plan(self.project, self._rows(), self.repo, write_tables=not self.read_only)
        return {"stages": [{"route": stage.modality, "status": stage.status, "visits": stage.sessions,
                            "left_out": len(stage.left_out), "reason": stage.reason[:1500]} for stage in stages],
                "left_out_tables": [f"<output>/{stage.modality}/left_out.tsv" for stage in stages if stage.left_out]}

    def tool_status(self) -> ToolResult:
        from .jobs import job_status
        from .scheduler import state_dir, status_text
        result: dict = {}
        if (state_dir(self.project) / "state.json").is_file():
            result["slurm"] = status_text(self.project)
        else:
            result["slurm"] = "no Slurm submission recorded for this project"
        job = job_status(self.project, update=not self.read_only)
        result["local_job"] = {key: job.get(key) for key in ("status", "phase", "started_at", "updated_at",
                                                             "error", "stages") if job.get(key)}
        records = {}
        for route in self.project.modalities:
            counts = Counter()
            for record in (self.output / route / "qc").glob(f"*_{route}.json"):
                with contextlib.suppress(OSError, ValueError, AttributeError):
                    counts[str(json.loads(record.read_text(encoding="utf-8")).get("status", "unknown"))] += 1
            if counts:
                records[route] = dict(counts)
        result["run_records"] = records or "no local run records yet"
        from .processing_log import log_path
        result["processing_log"] = (f"{self._rel(log_path(self.output))} (processing_log tool)"
                                    if log_path(self.output).is_file() else "not written yet")
        return result

    def tool_qc_summary(self, route: str = "", limit: object = None) -> ToolResult:
        count = _limit(limit, 20, 100)
        path = self.output / "qc_summary.json"
        if not path.is_file():
            return {"qc_summary": "not collected yet; the user can run ./run.sh qc or Collect QC evidence"}
        data = json.loads(path.read_text(encoding="utf-8"))
        routes = []
        for item in data.get("routes", []):
            if route and item.get("modality") != route:
                continue
            reviews = item.get("review_items", [])
            routes.append({"route": item.get("modality"), "attention": item.get("attention"),
                           "run_records": len(item.get("run_records", [])),
                           "review_flag_counts": item.get("review_flag_counts", {}),
                           "review_items": reviews[:count], "review_items_total": len(reviews),
                           "native_html_reports": item.get("native_html_reports"),
                           "latest_decisions": item.get("latest_decisions", {})})
        if route and not routes:
            raise ValueError(f"no QC entry for route {route}")
        return {"file": "<output>/qc_summary.json", "updated": datetime.fromtimestamp(
            path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "note": data.get("note", ""), "routes": routes}

    def tool_left_out(self, route: str = "", limit: object = None) -> ToolResult:
        count = _limit(limit, 30, 200)
        routes = [route] if route else list(self.project.modalities)
        if route and route not in self.project.modalities:
            raise ValueError(f"route {route} is not in this project")
        result = {}
        for name in routes:
            rows = _read_tsv(self.output / name / "left_out.tsv")
            findings = _read_tsv(self.output / name / "preflight.tsv")
            if not rows and not findings:
                continue
            result[name] = {
                "left_out_total": len(rows),
                "by_category": dict(Counter(row.get("category", "") for row in rows)),
                "left_out": [{key: row.get(key, "") for key in ("participant_id", "session_id", "status",
                                                                  "category", "reason")} for row in rows[:count]],
                "preflight_counts": dict(Counter(f"{row.get('level')} {row.get('code')}" for row in findings)),
                "preflight_errors": [{key: row.get(key, "") for key in ("code", "participant_id", "session_id",
                                                                          "detail")}
                                     for row in findings if row.get("level") == "ERROR"][:count]}
        return result or {"left_out": "no left_out.tsv or preflight.tsv yet; run the plan first"}

    def tool_log_tail(self, unit: str = "", path: str = "", lines: object = None) -> ToolResult:
        count = _limit(lines, LOG_LINES, MAX_LOG_LINES)
        files = self._files(unit, path)
        result = {"file": self._rel(files[0]), "lines": self._tail(files[0], count)}
        if len(files) > 1:
            result["other_logs"] = [self._rel(item) for item in files[1:12]]
        return result

    def tool_log_search(self, pattern: str = "", unit: str = "", path: str = "", limit: object = None) -> ToolResult:
        count = _limit(limit, 30, 100)
        if not isinstance(pattern, str) or not 0 < len(pattern.strip()) <= 200:
            raise ValueError("pattern must be plain text under 200 characters")
        needle = pattern.strip().lower()
        matches = []
        for file in self._files(unit, path)[:12]:
            size = file.stat().st_size
            with file.open("rb") as stream:
                start = max(0, size - SEARCH_WINDOW)
                stream.seek(start)
                text = stream.read().decode("utf-8", errors="replace")
            for number, line in enumerate(text.splitlines(), 1):
                if needle in line.lower():
                    matches.append({"file": self._rel(file), "line": number if not start else None,
                                    "text": line.strip()[:400]})
            if len(matches) >= count:
                break
        return {"pattern": pattern, "matches": matches[:count], "truncated": len(matches) > count}

    def tool_explain_failure(self, unit: str = "") -> ToolResult:
        from .scheduler import ERROR_LINE, INFRA_LOG, MEMORY_LOG, TIME_LOG, load_state
        target = self._unit(unit)
        root = self.output / target.route
        records = []
        tag = target.subject if target.route == "dwi" else target.tag
        candidates = [root / "qc" / f"{tag}_{target.route}.json", *sorted(root.glob(f"qc/{tag}_{target.route}_*.json"))]
        if target.route == "dwi" and target.session:
            candidates += sorted(root.glob(f"qc/{target.tag}_*.json"))
        for record in dict.fromkeys(candidates):
            if not record.is_file():
                continue
            try:
                data = json.loads(record.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                records.append({"file": self._rel(record), "error": f"unreadable ({exc})"})
                continue
            if isinstance(data, dict):
                records.append({"file": self._rel(record), **{key: data.get(key) for key in (
                    "status", "exit_code", "missing_products", "crash_files", "qc_error", "log") if data.get(key)}})
        slurm = load_state(self.project).get("units", {}).get(target.id)
        from .triage import unit_failure
        signature, _ = unit_failure(self.project, target.route, target.subject, target.session, slurm)
        if slurm:
            slurm = {"status": slurm.get("status"), "reason": slurm.get("reason"), "retries": slurm.get("retries"),
                     "attempts": [{key: attempt.get(key) for key in ("array", "task", "round", "slurm_state",
                                                                     "decision", "mem_gb", "time", "log")}
                                  for attempt in slurm.get("attempts", [])[-3:]]}
        left = [row for row in _read_tsv(root / "left_out.tsv") if row.get("participant_id") == target.subject
                and (not target.session or row.get("session_id") == target.session)]
        errors, causes = [], set()
        logs = self._unit_logs(target) if target.subject or target.route not in ("smri", "fmri", "dwi", "flair") else []
        for log in logs[:4]:
            for line in self._tail(log, 400):
                if ERROR_LINE.search(line):
                    errors.append({"file": self._rel(log), "text": line.strip()[:300]})
                for cause, pattern in (("memory", MEMORY_LOG), ("time", TIME_LOG), ("file_system", INFRA_LOG)):
                    if pattern.search(line):
                        causes.add(cause)
        return {"unit": target.id, "run_records": records, "slurm": slurm or "no Slurm record",
                "left_out": [{key: row.get(key, "") for key in ("session_id", "status", "category", "reason",
                                                                 "evidence")} for row in left],
                "last_error_lines": errors[-12:], "rerun_fixable_hints": sorted(causes),
                "failure_signature": signature.as_dict() if signature else
                "no catalog signature matched (src/unifiedneuroprep/data/failure_signatures.toml)",
                "logs": [self._rel(log) for log in logs[:8]],
                "retry_rule": "Slurm resubmits time, memory, preemption, node and file-system failures automatically "
                              "(at most 3 times); a matched failure signature decides by its retry class; data and "
                              "workflow errors stay left out until the input changes or the user runs "
                              "./run.sh run --retry-failed after fixing the cause."}

    def tool_processing_log(self, pattern: str = "", lines: object = None, limit: object = None) -> ToolResult:
        from .processing_log import log_path
        count, matches_max = _limit(lines, LOG_LINES, MAX_LOG_LINES), _limit(limit, 20, 60)
        path = log_path(self.output)
        if not path.is_file():
            return {"processing_log": "not written yet; it starts with the first ./run.sh plan, run or inventory",
                    "file": self._rel(path)}
        size = path.stat().st_size
        with path.open("rb") as stream:
            stream.seek(max(0, size - SEARCH_WINDOW))
            text = stream.read().decode("utf-8", errors="replace")
        # Entries only: the step notes (quoted "> " lines and their markers) come from explain_step.
        kept = [line[:500] for line in text.splitlines()
                if line.strip() and not line.startswith(">") and not line.startswith("<!-- explained:")]
        result = {"file": self._rel(path), "note": "step notes left out; explain_step returns them"}
        if not pattern:
            result["lines"] = kept[-count:]
            return result
        if not isinstance(pattern, str) or not 0 < len(pattern.strip()) <= 200:
            raise ValueError("pattern must be plain text under 200 characters")
        needle, entries, current = pattern.strip().lower(), [], []
        for line in kept:
            if line.startswith("## ") and current:
                entries.append(current)
                current = []
            if line.startswith("## ") or current:
                current.append(line)
        if current:
            entries.append(current)
        found = [entry for entry in entries if any(needle in line.lower() for line in entry)]
        result.update(pattern=pattern, entries=found[-matches_max:], matches=len(found),
                      truncated=len(found) > matches_max)
        return result

    def tool_explain_step(self, step: str = "") -> ToolResult:
        from .processing_log import explain, step_list
        if not step:
            return {"steps": step_list(), "note": "ask again with step=<route>:<key>"}
        if not isinstance(step, str) or len(step) > 80:
            raise ValueError("step must be <route>:<key> or a key")
        result = explain(step)
        return {"step": result["id"], "title": result["title"], "parts": result["parts"], "notes": result["notes"]}

    def tool_doctor(self) -> ToolResult:
        from .doctor import run_doctor
        report = run_doctor(self.config, registry=False, write_probe=not self.read_only)
        return {"summary": report["summary"], "exit_code": report["exit_code"],
                "checks": [{key: value for key, value in check.items() if value} for check in report["checks"]]}

    def tool_draft_qc_note(self, route: str = "", target: str = "", decision: str = "") -> ToolResult:
        if route not in self.project.modalities:
            raise ValueError(f"route must be one of {', '.join(self.project.modalities)}")
        if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", target):
            raise ValueError("target must be a subject/session label or all")
        if decision and decision not in ("accept", "rerun", "exclude"):
            raise ValueError("decision must be accept, rerun or exclude")
        subject, _, session = target.partition("_")
        evidence, lines = [], []
        path = self.output / "qc_summary.json"
        if path.is_file():
            for item in json.loads(path.read_text(encoding="utf-8")).get("routes", []):
                if item.get("modality") == route:
                    hits = [text for text in item.get("review_items", []) if target == "all" or target in text]
                    lines += [f"QC review item: {text}" for text in hits[:15]]
                    evidence.append("qc_summary.json")
        for row in _read_tsv(self.output / route / "left_out.tsv"):
            if target == "all" or (row.get("participant_id") == subject and
                                   (not session or row.get("session_id") == session)):
                lines.append(f"Left out ({row.get('status')}): {row.get('reason')}")
                evidence.append(f"{route}/left_out.tsv")
        for row in _read_tsv(self.output / route / "preflight.tsv"):
            if row.get("level") in ("ERROR", "WARN") and (target == "all" or (
                    row.get("participant_id") == subject and (not session or row.get("session_id") == session))):
                lines.append(f"Pre-flight {row.get('level')} {row.get('code')}: {row.get('detail')}")
                evidence.append(f"{route}/preflight.tsv")
        draft = (f"{route} {target}: " + ("; ".join(lines[:20]) if lines else "no automatic QC flags in the "
                                         "collected evidence") +
                 (f". Proposed decision: {decision}" if decision else "") +
                 ". Draft for researcher review; image findings, if any, must be confirmed visually.")
        return {"draft_note": draft[:3000], "evidence": list(dict.fromkeys(evidence)),
                "status": "text only; nothing recorded. Use the review tool to propose recording it."}

    def tool_dataset_catalog(self, name: str = "", limit: object = None) -> ToolResult:
        from .catalog import dataset_catalog
        return dataset_catalog(self.repo, name, limit)

    # ------------------------------------------------ proposals

    def command_for(self, name: str, arguments: dict) -> tuple[list[str], str]:
        """(argv, summary) of a state-changing CLI command, validated; nothing is stored or run."""
        config = str(self.config)
        if name == "run":
            retry = arguments.get("retry_failed", False)
            if not isinstance(retry, bool):
                raise ValueError("retry_failed must be true or false")
            argv = ["run", config, *(["--retry-failed"] if retry else [])]
            summary = ("Resubmit failed units and process ready routes" if retry else "Process ready routes") + \
                      " (Slurm: job arrays plus a finish job; otherwise on this computer)"
        elif name == "cancel":
            from .scheduler import state_dir
            if not (state_dir(self.project) / "state.json").is_file():
                raise ValueError("no Slurm submission is recorded for this project; nothing to cancel")
            argv, summary = ["cancel", config], "Cancel this project's queued and running Slurm jobs"
        elif name == "review":
            from .reviews import DECISIONS, _evidence
            modality, target = arguments.get("modality", ""), arguments.get("target", "")
            decision, note = arguments.get("decision", ""), arguments.get("note", "")
            evidence = arguments.get("evidence") or []
            if decision == "keep":
                decision = "accept"
            if modality not in self.project.modalities or decision not in DECISIONS:
                raise ValueError("review needs a project modality and decision accept, rerun or exclude")
            if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", target):
                raise ValueError("target must be a short subject/session label or all")
            if not isinstance(note, str) or len(note) > 2000:
                raise ValueError("note must be text under 2000 characters")
            evidence = [item.removeprefix("<output>/") if isinstance(item, str) else item for item in evidence]
            checked = _evidence(self.project, evidence)  # same validation as the review command
            argv = ["review", config, "--modality", modality, "--target", target, "--decision", decision]
            if note.strip():
                argv += ["--note", note.strip()]
            for item in checked:
                argv += ["--evidence", item]
            summary = f"Record researcher decision {decision} for {modality} {target}"
        else:
            raise ValueError(f"{name} is not a state-changing tool")
        return argv, summary

    @staticmethod
    def command_text(argv: list[str]) -> str:
        return "./run.sh " + " ".join(shlex.quote(part) for part in argv)

    def propose(self, name: str, arguments: dict, session: str = "") -> dict:
        argv, summary = self.command_for(name, arguments)
        config = str(self.config)
        proposal = {"id": secrets.token_urlsafe(12), "tool": name, "argv": argv, "project": config,
                    "command": self.command_text(argv),
                    "summary": summary, "session": session, "created": time.time()}
        with _PROPOSAL_LOCK:
            for key in [key for key, item in _PROPOSALS.items() if time.time() - item["created"] > PROPOSAL_TTL]:
                _PROPOSALS.pop(key)
            _PROPOSALS[proposal["id"]] = proposal
        self.log("proposal", session=session, proposal_id=proposal["id"], tool=name, command=proposal["command"])
        return proposal

    def execute_proposal(self, proposal_id: str, confirmed: bool,
                         executor: Callable[[dict], dict] | None = None, capture: bool = True) -> dict:
        """Run a stored proposal once after explicit confirmation; a cancellation discards it."""
        with _PROPOSAL_LOCK:
            proposal = _PROPOSALS.get(str(proposal_id))
            if proposal is None or proposal["project"] != str(self.config) or \
                    time.time() - proposal["created"] > PROPOSAL_TTL:
                proposal = None
            else:
                _PROPOSALS.pop(proposal["id"])
        if proposal is None:
            raise ValueError("no pending assistant proposal with this id for this project (expired or used)")
        if confirmed is not True:
            self.log("cancelled", session=proposal["session"], proposal_id=proposal["id"], command=proposal["command"])
            return {"status": "cancelled", "command": proposal["command"]}
        self.log("confirmed", session=proposal["session"], proposal_id=proposal["id"], command=proposal["command"])
        from .processing_log import log_step
        log_step(self.project, "all", "assistant", "info",
                 [f"assistant: {proposal['command']} confirmed by the user",
                  f"proposal {proposal['id']}; every assistant step: {self._rel(assistant_log_path(self.output))}"])
        try:
            result = (executor or (lambda item: run_cli(item["argv"], capture)))(proposal)
        except (OSError, ValueError, RuntimeError) as exc:
            result = {"exit_code": 2, "output": f"unifiedneuroprep: {exc}"}
        output = str(result.get("output", ""))
        self.log("executed", session=proposal["session"], proposal_id=proposal["id"], command=proposal["command"],
                 exit_code=result.get("exit_code"), output=output[-1000:])
        return {"status": "executed", "command": proposal["command"], **result}


def run_cli(argv: list[str], capture: bool = True) -> dict:
    """The same CLI entry point a person runs (./run.sh <argv>)."""
    from .cli import main
    if not capture:
        return {"exit_code": main(list(argv)), "output": ""}
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        code = main(list(argv))
    return {"exit_code": code, "output": buffer.getvalue()[-20000:]}


def ask_session(config: Path, question: str, provider: ChatProvider, confirm: Callable[[str], str] = input,
                out: Callable[[str], None] = print) -> int:
    """./run.sh ask project.toml "question": one question, tools, and a y/N prompt for a proposal."""
    assistant = Assistant(config, provider)
    result = assistant.ask(question)
    out(result["answer"])
    proposal = result["proposal"]
    if not proposal:
        return 0
    out(f"\nProposal: {proposal['summary']}")
    try:
        reply = confirm("Run this command? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        reply = ""
    executed = assistant.execute_proposal(proposal["id"], reply in ("y", "yes"), capture=False)
    if executed["status"] == "cancelled":
        out("Cancelled; nothing was run.")
        return 0
    if executed.get("output"):
        out(executed["output"])
    return int(executed.get("exit_code") or 0)

"""Failure triage: match failed units against the failure-signature catalog (data/failure_signatures.toml).

A signature names one known cause (a Slurm kill, a file-system error, a FreeSurfer or fMRIPrep message), the action
that fixes it and a retry class. The Slurm finish job uses the retry class to decide between a retry and a left-out
unit (scheduler.decide; units without a matching signature keep the older rule), and ``./run.sh status``,
``./run.sh triage`` and the assistant's explain_failure tool show the cause and the action, grouped by signature.

Logs are read from the end only (at most TAIL_BYTES per file), so huge logs never fill the memory.

Two optional catalog keys describe a tool that retries inside the same run: ``cleared_by`` (a later message showing
that the run went on past the failure: a match followed by it does not count) and ``overrides`` (an uncleared match
that the run ended with wins over log matches a plain rerun would answer - retry, retry-with-more-memory,
retry-with-more-time - e.g. a FreeSurfer Talairach failure over a "Killed", memory or time-limit line elsewhere in the
log; file-system (retry-clean) and user-decision rows keep catalog order, and a task Slurm stopped itself still goes
by its Slurm state).

Classify one log by hand: ``python -m unifiedneuroprep.triage --log <file> [--route fmri]``.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import sys
import tomllib

CATALOG = Path(__file__).resolve().parent / "data" / "failure_signatures.toml"
LESSONS = "docs/LESSONS.md"
RERUN_CLASSES = ("retry", "retry-with-more-memory", "retry-with-more-time")  # answered by a plain rerun
RETRY_CLASSES = ("retry", "retry-clean", "retry-with-more-memory", "retry-with-more-time",
                 "do-not-retry-data-problem", "user-decision")
# What the finish job does with each class (scheduler.decide): resubmit, resubmit with fresh work folders, leave out.
DECISION = {"retry": "retry", "retry-with-more-memory": "retry", "retry-with-more-time": "retry",
            "retry-clean": "retry_clean", "do-not-retry-data-problem": "review", "user-decision": "review"}
ROUTE_NAMES = ("any", "smri", "fmri", "dwi", "flair", "eeg")
TAIL_BYTES = 4 * 1024 * 1024  # bytes read from the end of one log
TOOL_LOGS = 4  # newest tool logs of a unit that are read
UNIT_LIST = 5  # units listed per signature in status


@dataclass(frozen=True)
class Signature:
    id: str
    routes: tuple[str, ...]
    slurm_states: tuple[str, ...]
    pattern: re.Pattern
    cause: str
    fix: str
    retry: str
    lesson: str
    example: str
    index: int  # position in the catalog = priority (first match wins)
    cleared_by: re.Pattern | None = None  # a later line that shows the tool recovered inside the same run
    overrides: bool = False  # an uncleared match wins over log matches of the RERUN_CLASSES

    def matches(self, text: str) -> bool:
        """The pattern occurs in the text, and (with cleared_by) its last occurrence is not followed by the
        message that shows the run went on past it."""
        if self.cleared_by is None:
            return self.pattern.search(text) is not None
        last = None
        for last in self.pattern.finditer(text):
            pass
        return last is not None and self.cleared_by.search(text, last.end()) is None

    @property
    def decision(self) -> str:
        return DECISION[self.retry]

    def applies(self, route: str) -> bool:
        return not route or "any" in self.routes or route in self.routes

    def lesson_ref(self) -> str:
        if not self.lesson:
            return ""
        section, _, row = self.lesson.partition(" :: ")
        return f'{LESSONS}, "{section}": "{row}"'

    def as_dict(self) -> dict:
        return {"id": self.id, "routes": list(self.routes), "retry_class": self.retry, "cause": self.cause,
                "fix": self.fix, "lesson": self.lesson_ref()}


def _signature(index: int, item: object) -> Signature:
    if not isinstance(item, dict):
        raise ValueError(f"signature {index + 1} must be a table")
    where = f"signature {item.get('id', index + 1)!r}"
    for key in ("id", "pattern", "cause", "fix", "retry", "example"):
        if not isinstance(item.get(key), str) or not item[key].strip():
            raise ValueError(f"{where}: {key} must be a nonempty string")
    if not re.fullmatch(r"[a-z][a-z0-9-]*", item["id"]):
        raise ValueError(f"{where}: id must be lowercase words joined by '-'")
    if item["retry"] not in RETRY_CLASSES:
        raise ValueError(f"{where}: retry must be one of {', '.join(RETRY_CLASSES)}")
    routes = item.get("routes", ["any"])
    if not isinstance(routes, list) or not routes or any(route not in ROUTE_NAMES for route in routes):
        raise ValueError(f"{where}: routes must list any, smri, fmri, dwi, flair or eeg")
    states = item.get("slurm_states", [])
    if not isinstance(states, list) or any(not isinstance(state, str) or not state.isupper() for state in states):
        raise ValueError(f"{where}: slurm_states must list upper-case Slurm states")
    lesson = item.get("lesson", "")
    if not isinstance(lesson, str) or (lesson and " :: " not in lesson):
        raise ValueError(f"{where}: lesson must be '<section> :: <row>' or empty")
    unknown = set(item) - {"id", "routes", "slurm_states", "pattern", "cause", "fix", "retry", "lesson", "example",
                           "cleared_by", "overrides"}
    if unknown:
        raise ValueError(f"{where}: unknown keys {', '.join(sorted(unknown))}")
    if not isinstance(item.get("overrides", False), bool):
        raise ValueError(f"{where}: overrides must be true or false")
    if "cleared_by" in item and (not isinstance(item["cleared_by"], str) or not item["cleared_by"].strip()):
        raise ValueError(f"{where}: cleared_by must be a nonempty string")
    try:
        pattern = re.compile(item["pattern"], re.IGNORECASE | re.MULTILINE)
        cleared = re.compile(item["cleared_by"], re.IGNORECASE | re.MULTILINE) if "cleared_by" in item else None
    except re.error as exc:
        raise ValueError(f"{where}: invalid pattern ({exc})") from exc
    return Signature(item["id"], tuple(routes), tuple(states), pattern, item["cause"].strip(), item["fix"].strip(),
                     item["retry"], lesson, item["example"], index, cleared, bool(item.get("overrides", False)))


def load_signatures(path: Path | None = None) -> tuple[Signature, ...]:
    """The catalog in priority order (validated; a broken catalog raises ValueError)."""
    return _load(str(path or CATALOG))


@lru_cache(maxsize=4)
def _load(path: str) -> tuple[Signature, ...]:
    with open(path, "rb") as stream:
        data = tomllib.load(stream)
    items = data.get("signature", [])
    if not isinstance(items, list) or not items:
        raise ValueError(f"{path}: no [[signature]] tables")
    signatures = tuple(_signature(index, item) for index, item in enumerate(items))
    ids = Counter(item.id for item in signatures)
    duplicate = [name for name, count in ids.items() if count > 1]
    if duplicate:
        raise ValueError(f"{path}: duplicate signature ids {', '.join(duplicate)}")
    return signatures


def by_id(name: str | None) -> Signature | None:
    return next((item for item in load_signatures() if item.id == name), None) if name else None


def classify(text: str, route: str = "") -> Signature | None:
    """The first signature (catalog order) whose pattern occurs in the text and that applies to the route; an
    uncleared match of an overriding signature (a data failure the run ended with) wins over earlier rows that a
    plain rerun would answer (see best)."""
    if not text:
        return None
    return best(*(item for item in load_signatures() if item.applies(route) and item.matches(text)))


def by_state(state: str, route: str = "") -> Signature | None:
    """The signature a Slurm state alone stands for (TIMEOUT, OUT_OF_MEMORY, PREEMPTED, NODE_FAIL, ...)."""
    return next((item for item in load_signatures() if state in item.slurm_states and item.applies(route)), None)


def best(*candidates: Signature | str | None) -> Signature | None:
    """The highest-priority signature among the candidates (ids or signatures; None ignored), in catalog order;
    an overriding signature (a data failure the run ended with) first drops the candidates a plain rerun would
    answer (RERUN_CLASSES)."""
    found = [by_id(item) if isinstance(item, str) else item for item in candidates]
    found = [item for item in found if item is not None]
    if any(item.overrides for item in found):
        found = [item for item in found if item.overrides or item.retry not in RERUN_CLASSES]
    return min(found, key=lambda item: item.index) if found else None


def choose(slurm_state: str, route: str, candidates: list, text: str = "") -> Signature | None:
    """The signature of one ended task: the state's own signature when Slurm stopped the task (time, memory,
    preemption, node), else the best of the log matches."""
    if slurm_state not in ("FAILED", "COMPLETED", "unknown", ""):
        state = by_state(slurm_state, route)
        if state is not None:
            return state
    return best(*candidates, classify(text, route))


def read_tail(path: str | Path, start: int = 0, limit: int = TAIL_BYTES) -> str:
    """Text of a file from byte offset start, but at most its last limit bytes; "" when unreadable."""
    try:
        with open(path, "rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            stream.seek(max(start, size - limit, 0))
            return stream.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


# ---------------------------------------------------------------- failed units of a project

def _tool_logs(project, route: str, subject: str, session: str) -> list[Path]:
    logs = project.output / route / "logs"
    if not subject:
        pattern = "*.log"
    elif route == "dwi" and not session:
        pattern = f"{subject}_*.log"
    else:
        pattern = (f"{subject}_{session}_*.log" if session else f"{subject}_*.log")
    try:
        found = [path for path in logs.glob(pattern) if path.is_file()]
        return sorted(found, key=lambda path: path.stat().st_mtime, reverse=True)[:TOOL_LOGS]
    except OSError:
        return []


def unit_text(project, route: str, subject: str = "", session: str = "", record: dict | None = None,
              extra: str = "") -> tuple[str, str]:
    """(log text, main evidence path) of one unit: Slurm reason, task output, task outcome and tool logs."""
    from .scheduler import state_dir
    parts, evidence = [extra or ""], ""
    if record:
        parts.append(record.get("reason", ""))
        attempts = record.get("attempts") or []
        if attempts:
            last = attempts[-1]
            evidence = last.get("log", "")
            parts.append(read_tail(evidence) if evidence else "")
            outcome = state_dir(project) / "attempts" / f"{last.get('array')}_{last.get('task')}.json"
            try:
                data = json.loads(outcome.read_text(encoding="utf-8"))
                parts += [str(data.get("error", "")), str(data.get("hint", ""))]
            except (OSError, ValueError):
                pass
    tool_logs = _tool_logs(project, route, subject, session)  # newest first
    for path in reversed(tool_logs):  # oldest first, so that "later in the text" means later in time
        parts.append(read_tail(path))
    if tool_logs:
        evidence = evidence or str(tool_logs[0])
    return "\n".join(part for part in parts if part), evidence


def unit_failure(project, route: str, subject: str = "", session: str = "", record: dict | None = None,
                 extra: str = "") -> tuple[Signature | None, str]:
    """(signature or None, evidence path) of one failed unit; a decision the finish job recorded wins."""
    recorded = by_id((record or {}).get("failure"))
    text, evidence = unit_text(project, route, subject, session, record, extra)
    if recorded is not None:
        return recorded, evidence
    attempts = (record or {}).get("attempts") or []
    state = attempts[-1].get("slurm_state", "") if attempts else ""
    return choose(state or "", route, [], text), evidence


def _short(text: str, limit: int = 240) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def collect_failures(project, rows=None, state: dict | None = None, alive: dict | None = None) -> list[dict]:
    """Every failed unit of the project: Slurm units retrying or left out by the finish job, and visits whose run
    record says failed (local runs, or Slurm runs not yet classified). One dict per unit, with its signature."""
    from .extensions import load_extensions
    from .inventory import discover
    from .leftout import _processing_state
    from .scheduler import VISIT_ROUTES, _repo, attempt_state, eligible_rows, load_state
    state = load_state(project) if state is None else state
    alive = alive or {}
    failures: list[dict] = []
    seen: set[str] = set()
    for uid, record in state.get("units", {}).items():
        status, retries = record.get("status"), int(record.get("retries", 0))
        attempts = record.get("attempts") or []
        # A retry array that is queued or running records the unit as "submitted" again; judge its last failure.
        retried = status == "submitted" and retries > 0 and len(attempts) > 1
        if not (status in ("left_out", "retrying") or retried) or record.get("route") not in project.modalities:
            continue
        view = {**record, "attempts": attempts[:-1]} if retried else record
        signature, evidence = unit_failure(project, record["route"], record.get("subject", ""),
                                           record.get("session", ""), view)
        reason = record.get("reason") or (f"{attempts[-2].get('slurm_state', 'failed')}; retry {retries} submitted"
                                          if retried else "")
        seen.add(uid)
        failures.append({"unit": uid, "route": record["route"], "subject": record.get("subject", ""),
                         "session": record.get("session", ""), "state": "retrying" if retried else
                         status.replace("_", " "), "retries": retries,
                         "signature": signature.id if signature else "", "reason": _short(reason),
                         "evidence": evidence})
    if rows is None:
        try:
            rows = discover(project.bids, load_extensions(_repo()))
        except OSError:
            rows = []
    for route in project.modalities:
        if route not in (*VISIT_ROUTES, "eeg"):
            continue
        visits = [row for row in rows if row.eeg] if route == "eeg" else eligible_rows(project, route, rows)
        for row in visits:
            subject, session = row.participant_id, row.session_id
            slurm_id = f"{route}:{subject}" if route in ("dwi", "eeg") else \
                ":".join(p for p in (route, subject, session) if p)
            uid = ":".join(p for p in (route, subject, session) if p)
            if uid in seen or slurm_id in seen or (route == "eeg" and "eeg" in seen):
                continue
            record = state.get("units", {}).get(slurm_id) or (state.get("units", {}).get("eeg", {})
                                                              if route == "eeg" else {})
            attempts = record.get("attempts") or []
            if attempts and attempt_state(alive, attempts[-1]):
                continue  # queued or running again
            try:
                complete, failure, evidence = _processing_state(project, route, subject, session)
            except (OSError, ValueError):
                continue
            if complete or not failure or (route != "eeg" and "status failed" not in failure):
                continue
            log = ""
            if evidence.endswith(".json"):
                try:
                    log = json.loads(Path(evidence).read_text(encoding="utf-8")).get("log", "") or ""
                except (OSError, ValueError, AttributeError):
                    log = ""
            signature, found = unit_failure(project, route, subject, session, None,
                                            failure + "\n" + (read_tail(log) if log else ""))
            seen.add(uid)
            failures.append({"unit": uid, "route": route, "subject": subject, "session": session,
                             "state": "failed", "retries": 0, "signature": signature.id if signature else "",
                             "reason": _short(failure), "evidence": log or found or evidence})
    return failures


def group_failures(failures: list[dict]) -> list[dict]:
    """One group per signature (most units first; unclassified last), with cause, fix and the units."""
    groups: dict[str, dict] = {}
    for item in failures:
        key = item["signature"] or "unclassified"
        if key not in groups:
            signature = by_id(item["signature"])
            groups[key] = ({**signature.as_dict(), "units": []} if signature else
                           {"id": "unclassified", "routes": [], "retry_class": "existing rule",
                            "cause": "No catalog signature matched the logs.",
                            "fix": "Read the reason and the last error lines (./run.sh status, the assistant's "
                                   "explain_failure tool, or the log). Unmatched failures keep the older rule: time, "
                                   "memory, preemption, node and file-system hints are retried, other errors are "
                                   "left out until ./run.sh run project.toml --retry-failed.",
                            "lesson": "", "units": []})
            groups[key]["routes"] = []
        group = groups[key]
        group["units"].append({key2: item[key2] for key2 in ("unit", "state", "reason", "evidence")})
        if item["route"] not in group["routes"]:
            group["routes"].append(item["route"])
    ordered = sorted(groups.values(), key=lambda group: (group["id"] == "unclassified", -len(group["units"]),
                                                         group["id"]))
    for group in ordered:
        group["count"] = len(group["units"])
    return ordered


def status_lines(failures: list[dict]) -> list[str]:
    """Compact lines for ./run.sh status: one block per signature with the count, cause, action and units."""
    if not failures:
        return []
    lines = ["Failures by cause (details: ./run.sh triage project.toml):"]
    for group in group_failures(failures):
        lines.append(f"  {group['count']} x {group['id']} [{group['retry_class']}] {group['cause']}")
        lines.append(f"      action: {group['fix']}")
        units = [f"{item['unit']} ({item['state']})" for item in group["units"][:UNIT_LIST]]
        more = group["count"] - len(units)
        lines.append("      units: " + ", ".join(units) + (f" (+{more} more)" if more > 0 else ""))
    return lines


def triage_report(project) -> dict:
    from .scheduler import alive_jobs
    try:
        alive, note = alive_jobs(), ""
    except RuntimeError as exc:
        alive, note = {}, f"queue unavailable: {exc}"
    failures = collect_failures(project, alive=alive)
    return {"project": project.name, "output": str(project.output), "note": note, "failures": len(failures),
            "groups": group_failures(failures), "catalog": str(CATALOG)}


def render(report: dict) -> str:
    lines = [f"UnifiedNeuroPrep triage for {report['project']} ({report['output']}): {report['failures']} failed "
             f"unit(s), {len(report['groups'])} cause(s)" + (f" ({report['note']})" if report["note"] else "")]
    if not report["groups"]:
        return "\n".join(lines + ["No failed units."]) + "\n"
    width = max(len(group["id"]) for group in report["groups"])
    lines += ["", f"{'count':>5}  {'signature':{width}}  {'retry class':26}  routes"]
    for group in report["groups"]:
        lines.append(f"{group['count']:>5}  {group['id']:{width}}  {group['retry_class']:26}  "
                     f"{', '.join(group['routes'])}")
    for group in report["groups"]:
        lines += ["", f"{group['id']} ({group['count']}): {group['cause']}", f"  action: {group['fix']}"]
        if group["lesson"]:
            lines.append(f"  lesson: {group['lesson']}")
        for item in group["units"]:
            detail = f"  - {item['unit']} ({item['state']})"
            if group["id"] == "unclassified" and item["reason"]:
                detail += f": {item['reason']}"
            if item["evidence"]:
                detail += f"  log: {item['evidence']}"
            lines.append(detail)
    return "\n".join(lines) + "\n"


def main(project, as_json: bool = False, out=print) -> int:
    report = triage_report(project)
    out(json.dumps(report, indent=1) if as_json else render(report).rstrip("\n"))
    return 0


def _cli(argv: list[str]) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="python -m unifiedneuroprep.triage",
                                     description="match one log file against the failure-signature catalog")
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--route", default="", help="route the log belongs to (default: any)")
    args = parser.parse_args(argv)
    signature = classify(read_tail(args.log), args.route)
    if signature is None:
        print("no signature matched")
        return 1
    print(json.dumps(signature.as_dict(), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))

"""Plain-language processing log of a project, and the step notes it is built from.

The notes (pipelines/common/step_notes.txt) say for every processing step why it is there, what it does (numbered
sub-steps), what it produces, what it changes in the images or numbers and, where it matters, its main limitation, in
words a clinician or an imaging physicist can follow.

While a project runs, the runner appends to <output>/logs/processing_log.md: one entry per stage ("## <time> · <step>:
<event> [(job <id>)]", then short bullet details: counts and where the detailed records are). The first time a step
appears in the log, its notes follow, so the log explains itself once and stays short afterwards. Writing never fails
the caller: every error becomes a warning on stderr. Several Slurm tasks may write at once (file lock).

The machine records stay where they are: run records <output>/<route>/qc/*.json, tool logs <output>/<route>/logs/,
<output>/<route>/preflight.tsv and left_out.tsv, the Slurm registry and job outputs, <output>/logs/status_report.txt.

  python -m unifiedneuroprep.processing_log check            parse the notes and report problems (exit 1 on any)
  python -m unifiedneuroprep.processing_log explain <route:step>   print the notes of one step
Standard library only.
"""
from __future__ import annotations

from collections import Counter
import contextlib
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys

try:
    import fcntl
except ImportError:  # pragma: no cover - platforms without fcntl write without the lock
    fcntl = None

LOG_NAME = "processing_log.md"
FIELDS = ["step", "title", "part_of", "why", "does", "output", "signal", "limit", "short_signal", "short_limit",
          "guide"]
ROUTES = {"all": "all routes", "smri": "sMRI", "fmri": "fMRI", "dwi": "DWI", "eeg": "EEG", "flair": "FLAIR"}
EVENTS = ("planned", "submitted", "started", "done", "warning", "stopped", "info")
LABELS = (("output", "Output"), ("signal", "Signal"), ("limit", "Limitation"))
# The step a route's processing starts with (route start / done / submitted entries).
MAIN_STEP = {"smri": "fmriprep", "fmri": "fmriprep", "dwi": "qsiprep", "eeg": "preprocess", "flair": "lstai"}
MAX_DETAILS = 12
MAX_DETAIL_CHARS = 400


def notes_file() -> Path:
    """pipelines/common/step_notes.txt of this checkout (UNIFIEDNEUROPREP_STEP_NOTES overrides it)."""
    if os.environ.get("UNIFIEDNEUROPREP_STEP_NOTES"):
        return Path(os.environ["UNIFIEDNEUROPREP_STEP_NOTES"])
    home = os.environ.get("UNIFIEDNEUROPREP_HOME")
    repo = Path(home) if home else Path(__file__).resolve().parents[2]
    return repo / "pipelines" / "common" / "step_notes.txt"


def logs_dir(output: Path) -> Path:
    """<output>/logs/: the project-wide logs (processing log, assistant log, status report, Slurm job outputs)."""
    return Path(output) / "logs"


def log_path(output: Path) -> Path:
    return logs_dir(output) / LOG_NAME


# ---------------------------------------------------------------- notes

def load(path: Path | None = None) -> list[dict]:
    """-> ordered list of note dicts (keys: id, route, key + FIELDS; does is a list)."""
    path = Path(path or notes_file())
    notes, cur, last = [], None, None
    with path.open(encoding="utf-8") as fh:
        for n, raw in enumerate(fh, 1):
            line = raw.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            m = re.match(r"^\[([a-z]+):([a-z0-9_]+)\]\s*$", line)
            if m:
                cur = {"id": "%s:%s" % m.groups(), "route": m.group(1), "key": m.group(2)}
                cur.update({f: "" for f in FIELDS})
                cur["does"] = []
                notes.append(cur)
                last = None
                continue
            if cur is None:
                raise ValueError("%s line %d: text before the first [route:key] block" % (path, n))
            if last == "does" and line.startswith("  - "):
                cur["does"].append(line[4:].strip())
                continue
            if line.startswith("  ") and last:
                if last == "does":
                    if not cur["does"]:
                        raise ValueError("%s line %d: 'does:' items start with '  - '" % (path, n))
                    cur["does"][-1] = (cur["does"][-1] + " " + line.strip()).strip()
                else:
                    cur[last] = (cur[last] + " " + line.strip()).strip()
                continue
            m = re.match(r"^([a-z_]+):\s?(.*)$", line)
            if not m or m.group(1) not in FIELDS:
                raise ValueError("%s line %d: expected '<field>: text' with a field of %s" % (path, n, FIELDS))
            last = m.group(1)
            if last == "does":
                if m.group(2).strip():
                    raise ValueError("%s line %d: write the 'does:' items on their own '  - ' lines" % (path, n))
            else:
                cur[last] = m.group(2).strip()
    return notes


def parts(notes: list[dict], x: dict) -> list[dict]:
    return [y for y in notes if y["route"] == x["route"] and y["part_of"] == x["key"]]


def problems(notes: list[dict]) -> list[str]:
    out, ids = [], {}
    for x in notes:
        if x["id"] in ids:
            out.append("duplicate block " + x["id"])
        ids[x["id"]] = x
        if x["route"] not in ROUTES:
            out.append("%s: unknown route (known: %s)" % (x["id"], ", ".join(ROUTES)))
        if not x["title"]:
            out.append(x["id"] + ": no title")
    for x in notes:
        kids = parts(notes, x)
        if x["part_of"] and "%s:%s" % (x["route"], x["part_of"]) not in ids:
            out.append("%s: part_of %s does not exist" % (x["id"], x["part_of"]))
        need = ("why", "does", "output", "signal") + (() if x["part_of"] else ("short_signal",))
        if kids:
            need = ("short_signal",)
        miss = [f for f in need if not x[f]]
        if miss:
            out.append("%s: missing %s" % (x["id"], ", ".join(miss)))
        if bool(x["limit"]) != bool(x["short_limit"]) and not x["part_of"] and not kids:
            out.append("%s: limit and short_limit go together (both or neither)" % x["id"])
    return out


def find(notes: list[dict], route: str, key: str) -> dict | None:
    """The note of route:key, else the shared all:key."""
    for r in (route, "all"):
        for x in notes:
            if x["route"] == r and x["key"] == key:
                return x
    return None


def explained(notes: list[dict], x: dict) -> list[dict]:
    """The notes printed for step x: its parts when it has any, else itself."""
    return parts(notes, x) or [x]


def heading(x: dict | None, route: str, key: str) -> str:
    """Step name in a log entry: route label (except shared steps), step number, title."""
    label = ROUTES.get(route, route) if route != "all" else ""
    if x is None:
        return " ".join(item for item in (label, key) if item)
    number = x["step"] if x["step"] and x["step"] != "-" else ""
    return " ".join(item for item in (label, number, x["title"]) if item)


def note_md(x: dict) -> str:
    head = "%s %s" % (x["step"], x["title"]) if x["step"] and x["step"] != "-" else x["title"]
    lines = ["> **%s.** %s" % (head, x["why"]), ">"]
    lines += ["> %d. %s" % (i, d) for i, d in enumerate(x["does"], 1)]
    lines.append(">")
    lines += ["> **%s:** %s  " % (lab, x[f]) for f, lab in LABELS if x[f]]
    lines[-1] = lines[-1].rstrip()
    return "\n".join(lines)


def _closest(notes: list[dict], query: str) -> dict | None:
    """Best note for a loose name such as "EEG cleaning" or "all:clean_eeg" (word overlap with id and title)."""
    words = {w for w in re.split(r"[^a-z0-9]+", query.lower()) if w and w not in ("all", "step", "the", "of")}
    if not words:
        return None
    def score(y: dict) -> int:
        have = set(re.split(r"[^a-z0-9]+", (y["id"] + " " + y.get("title", "")).lower()))
        return sum(1 for w in words if w in have or any(h.startswith(w[:5]) for h in have if len(w) >= 5))
    ranked = sorted(((score(y), y["id"], y) for y in notes), key=lambda item: (-item[0], item[1]))
    if ranked and ranked[0][0] > 0 and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
        return ranked[0][2]
    return None


def explain(step: str, route: str = "") -> dict:
    """{"id", "title", "notes": [note dicts], "text": markdown} of one step; ValueError when unknown."""
    text = (step or "").strip()
    if ":" in text:
        route, text = text.split(":", 1)
    notes = load()
    x = find(notes, route or "all", text) if text else None
    if x is None and not route:
        matches = [y for y in notes if y["key"] == text]
        x = matches[0] if len(matches) == 1 else None
        if len(matches) > 1:
            raise ValueError(f"step {text!r} exists in several routes: " + ", ".join(y["id"] for y in matches))
    if x is None:
        x = _closest(notes, step)
    if x is None:
        raise ValueError(f"no notes for step {step!r}; steps: " + ", ".join(y["id"] for y in notes))
    shown = explained(notes, x)
    return {"id": x["id"], "title": heading(x, x["route"], x["key"]),
            "parts": [y["id"] for y in parts(notes, x)],
            "notes": [{key: y[key] for key in ("id", "step", "title", "why", "does", "output", "signal", "limit")}
                      for y in shown],
            "text": "\n>\n".join(note_md(y) for y in shown)}


def step_list() -> list[dict]:
    return [{"id": x["id"], "title": heading(x, x["route"], x["key"]), "part_of": x["part_of"]}
            for x in load() if x["guide"] != "no"]


# ---------------------------------------------------------------- the processing log

def _header(name: str) -> str:
    return ("# %s: processing log\n\n"
            "Written by UnifiedNeuroPrep while the project runs, in plain words: what was done to this dataset, "
            "when, and how many visits it reached. The first time a step appears, its notes follow: why it is "
            "there, what it does, what changes in the data, and its main limitation. The detailed records stay in "
            "the run records, tool logs, pre-flight and left-out tables named in the entries. Notes: "
            "pipelines/common/step_notes.txt.\n" % (name or "project"))


def _clean(detail: object) -> str:
    text = " ".join(str(detail).split())
    return text if len(text) <= MAX_DETAIL_CHARS else text[:MAX_DETAIL_CHARS - 3] + "..."


def _write(output: Path, name: str, route: str, step: str, event: str, details, job: str | None) -> None:
    if event not in EVENTS:
        raise ValueError(f"unknown event {event!r} (one of {', '.join(EVENTS)})")
    try:
        notes = load()
    except (OSError, ValueError) as exc:
        print(f"unifiedneuroprep: WARNING step notes not read ({exc}); log entry written without them",
              file=sys.stderr)
        notes = []
    x = find(notes, route, step)
    if x is None and notes:
        print(f"unifiedneuroprep: WARNING no notes for {route}:{step} in {notes_file()} (entry written without "
              "them)", file=sys.stderr)
    job = job if job is not None else os.environ.get("SLURM_JOB_ID")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    entry = ["", "## %s · %s: %s%s" % (stamp, heading(x, route, step), event, " (job %s)" % job if job else "")]
    items = [_clean(d) for d in (details or []) if d is not None and str(d).strip()]
    if len(items) > MAX_DETAILS:
        items = items[:MAX_DETAILS - 1] + [f"... {len(items) - MAX_DETAILS + 1} more"]
    entry += ["- " + item for item in items]
    path = log_path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as fh:
        if fcntl is not None:
            fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            fh.seek(0)
            old = fh.read()
            marker = "<!-- explained: %s -->" % (x["id"] if x else f"{route}:{step}")
            out = []
            if not old.strip():
                out.append(_header(name))
            out += entry
            if x is not None and marker not in old:
                out.append("")
                out.append("\n>\n".join(note_md(y) for y in explained(notes, x)))
                out.append(marker)
            fh.seek(0, 2)
            fh.write("\n".join(out) + "\n")
            fh.flush()
        finally:
            if fcntl is not None:
                fcntl.flock(fh, fcntl.LOCK_UN)


def log_step(project, route: str, step: str, event: str = "done", details=(), *, job: str | None = None) -> bool:
    """Append one entry to <output>/logs/processing_log.md. Never raises: False (and a warning) when not written.

    project: anything with .output (and optionally .name); route: a route name or "all"; step: a notes key.
    """
    try:
        _write(Path(project.output), str(getattr(project, "name", "") or ""), route, step, event,
               list(details or []), job)
        return True
    except Exception as exc:  # noqa: BLE001 - the log must never stop processing
        print(f"unifiedneuroprep: WARNING processing log not written ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return False


# ---------------------------------------------------------------- entries the runner writes

def _visits(n: int, unit: str = "visit") -> str:
    return f"{n} {unit}{'' if n == 1 else 's'}"


def log_inventory(project, rows, index: Path) -> None:
    try:
        subjects = Counter(row.participant_id for row in rows)
        per = ", ".join(f"{name} {sum(1 for row in rows if getattr(row, name, False))}"
                        for name in ("smri", "fmri", "dwi", "eeg", "flair"))
        details = [f"{_visits(len(rows))} of {len(subjects)} subjects "
                   f"({sum(1 for n in subjects.values() if n > 1)} with several visits)",
                   f"visits with: {per}", f"index: {index}"]
    except Exception as exc:  # noqa: BLE001
        print(f"unifiedneuroprep: WARNING processing log: inventory entry not written ({exc})", file=sys.stderr)
        return
    log_step(project, "all", "inventory", "done", details)


def _preflight_counts(path: Path) -> Counter:
    import csv
    counts: Counter = Counter()
    with contextlib.suppress(OSError, ValueError):
        with path.open(newline="", encoding="utf-8") as stream:
            counts.update(row.get("level", "") for row in csv.DictReader(stream, delimiter="\t"))
    return counts


def log_plan(project, stages) -> None:
    """One pre-flight entry per route of the plan: errors, left-out visits, warnings, what happens next."""
    for stage in stages:
        try:
            route = stage.modality
            table = Path(project.output) / route / "preflight.tsv"
            counts = _preflight_counts(table) if table.is_file() else Counter()
            left = Counter(item[2] for item in getattr(stage, "left_out", ()) or ())
            details = []
            if route in ROUTES and route != "all":
                details.append(f"{counts['ERROR']} errors ({sum(left.values())} visits left out"
                               + (": " + ", ".join(f"{k} {n}" for k, n in left.most_common()) if left else "")
                               + f"), {counts['WARN']} warnings")
            if table.is_file():
                details.append(f"full list: {table}")
            if route in ROUTES and route != "all":
                from .duplicates import summary as duplicate_summary
                copies = duplicate_summary(project, route)
                if copies:
                    details.append(copies)
            if left:
                details.append(f"left-out visits: {Path(project.output) / route / 'left_out.tsv'}")
            if stage.status == "ready":
                details.append(f"nothing blocks: {_visits(stage.sessions)} can be processed")
                event = "done"
            elif stage.status == "blocked":
                details.append(f"blocked: {stage.reason}")
                event = "stopped"
            else:
                details.append(f"skipped: {stage.reason}")
                event = "info"
            log_step(project, route, "preflight" if route in ROUTES else "extension", event, details)
            notice = Path(project.output) / route / "sdc_plan_notice.md"
            if route in ("fmri", "dwi") and notice.is_file():  # the per-site SDC plan (sdc_plan.py)
                lines = [line for line in notice.read_text(encoding="utf-8").splitlines()
                         if line.strip() and not line.startswith("=")]
                if lines and lines[0].startswith("WARNING:"):
                    log_step(project, route, "preflight", "warning", lines + [f"notice: {notice}"])
        except Exception as exc:  # noqa: BLE001
            print(f"unifiedneuroprep: WARNING processing log: plan entry not written ({exc})", file=sys.stderr)


# Run records per route and step: (step key, record name suffix, unit word).
RECORDS = {
    "smri": (("fmriprep", "_smri.json", "visit"), ("images", "_smri_images.json", "visit"),
             ("features", "_smri_surface.json", "visit"), ("mni", "_smri_mni.json", "visit"),
             ("auto_qc", "_smri_auto.json", "visit")),
    "fmri": (("fmriprep", "_fmri.json", "visit"), ("connectivity", "_fmri_fc.json", "visit"),
             ("auto_qc", "_fmri_auto.json", "visit")),
    "dwi": (("qsiprep", "_dwi.json", "subject"), ("recon", "_qsirecon.json", "reconstruction"),
            ("matrices", "_sc.json", "matrix record"), ("auto_qc", "_dwi_auto.json", "subject")),
    "flair": (("lstai", "_flair.json", "visit"), ("regional", "_flair_regions.json", "visit")),
}


def route_counts(output: Path, route: str) -> list[tuple[str, str]]:
    """[(step, detail)] from the run records of a route: how many units each step completed or failed."""
    result = []
    folder = Path(output) / route / "qc"
    for step, suffix, unit in RECORDS.get(route, ()):
        status: Counter = Counter()
        for record in folder.glob("*" + suffix) if folder.is_dir() else ():
            try:
                status[str(json.loads(record.read_text(encoding="utf-8")).get("status", "unknown"))] += 1
            except (OSError, ValueError, AttributeError):
                status["unreadable"] += 1
        if not status:
            continue
        complete = status.pop("complete", 0)
        rest = ", ".join(f"{n} {name}" for name, n in status.most_common())
        result.append((step, f"{_visits(complete, unit)} complete" + (f", {rest}" if rest else "")
                       + f" (run records {folder}/*{suffix})"))
    return result


def log_route_counts(project, route: str) -> int:
    """A "done" entry per step that has run records (local route end, Slurm finish job); returns the entries."""
    try:
        output = Path(project.output)
        if route == "eeg":
            manifest = output / "eeg" / "processing_manifest.json"
            if manifest.is_file():
                data = json.loads(manifest.read_text(encoding="utf-8"))
                results = data.get("results", {}) if isinstance(data, dict) else {}
                counts = ", ".join(f"{n} {name}" for name, n in sorted(results.items()))
                log_step(project, "eeg", "preprocess", "done", [
                    f"{data.get('recordings', 0)} recordings; conditions: {counts or 'none'}",
                    f"summary: {output / 'eeg' / 'index.csv'}"])
                if getattr(project, "eeg_source", False):
                    log_step(project, "eeg", "source", "done", ["source features beside each condition "
                                                                "(roi_timeseries.npz, connectivity per band)"])
                    return 2
                return 1
            return 0
        counts = route_counts(output, route)
        for step, detail in counts:
            log_step(project, route, step, "done", [detail])
        return len(counts)
    except Exception as exc:  # noqa: BLE001
        print(f"unifiedneuroprep: WARNING processing log: counts of {route} not written ({exc})", file=sys.stderr)
        return 0


def log_qc(project, path: Path, summary: dict) -> None:
    try:
        details = [f"{item.get('modality')}: {item.get('attention')}" for item in summary.get("routes", [])]
        details += [f"evidence index: {path}",
                    "a researcher decides; record decisions with ./run.sh review (or the workbench)"]
        log_step(project, "all", "qc", "done", details)
    except Exception as exc:  # noqa: BLE001
        print(f"unifiedneuroprep: WARNING processing log: QC entry not written ({exc})", file=sys.stderr)


def log_package(project, archives, shareable: bool = False) -> None:
    archives = list(archives or [])
    if archives:
        log_step(project, "all", "package", "done",
                 [f"{len(archives)} local archive(s), each with a SHA-256 manifest.json beside it"] +
                 (["shareable: local paths, home folder, user and host names replaced in the text records "
                   "(rewritten members and their SHA-256 in manifest.json)"] if shareable else []) +
                 [str(path) for path in archives] + ["nothing is uploaded"])
    else:
        log_step(project, "all", "package", "info", ["no processed outputs to package yet"])


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["check"]:
        notes = load()
        found = problems(notes)
        for item in found:
            print("PROBLEM " + item)
        print(f"{len(notes)} notes, {len(found)} problems ({notes_file()})")
        return 1 if found else 0
    if argv[:1] == ["explain"] and len(argv) == 2:
        result = explain(argv[1])
        print(f"{result['title']} ({result['id']})\n\n{result['text']}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())

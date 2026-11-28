"""Automatic Slurm scheduling: one job array per route, a dependent finish job and bounded retries.

`./run.sh run project.toml` on a Slurm cluster (``[execution].backend = "auto"`` finds ``sbatch``):

1. The plan decides which routes are ready and which visits are left out (unchanged).
2. Every ready route is split into work units: one (subject, session) visit for sMRI, fMRI and FLAIR, one subject for
   DWI (QSIPrep processes a subject's visits together) and EEG, the whole route for extensions. Units that are
   complete (run records, input fingerprints, finished step records) are skipped, units whose job is still queued or
   running are skipped, and the rest are written to a task list.
3. ONE array per route (``%max_concurrent``) runs ``run project.toml --unit <unit>`` for one task line; that is the
   same local code, for exactly one unit, inside the task's allocation (an EEG task line holds
   ``[slurm.eeg].subjects_per_task`` subject units, run in one call; the finish job collects the EEG route index).
   Every request is capped at the partition's longest time (``[slurm].max_time``, else sinfo). If sbatch refuses
   an array part-way, the accepted arrays still get their finish job and the refused units are recorded as
   ``not_submitted``, so the next ``run`` submits exactly those. A task takes a per-unit lock, exits 0 at once
   when the unit is complete or another live job holds it, and writes its outcome to a record for the finish job.
4. A finish job (``--dependency=afterany``) classifies every task from its sacct state and logs. A failed task
   whose logs match the failure-signature catalog (triage.py, data/failure_signatures.toml) follows the
   signature's retry class; other tasks follow the older rule. Causes a rerun fixes are resubmitted automatically,
   at most ``max_retries`` (3) times per unit, every retry with 2 x the time (at most 47 h) and 1.5 x the memory:
   TIMEOUT, OUT_OF_MEMORY, PREEMPTED, NODE_FAIL, BOOT_FAIL, CANCELLED, no accounting record, and file-system errors
   ("Input/output error", "Stale file handle") after the unit's work folders are dropped. Data and workflow errors
   (and signatures that need a person) are never resubmitted: the unit goes to the route's left_out.tsv with the
   reason, the cause and the fix. The retries go into new arrays with a new finish job, which is the only way anything is resubmitted.
   When nothing is left to retry and no array of the project is alive, the finish job writes the route indexes and
   left-out tables, collects QC, writes the packages and a status report.

There is no polling loop: the finish job waits through a dependency. The registry
``<output>/.unifiedneuroprep/slurm/state.json`` (written to a temporary name and renamed, under a file lock) records
every array, task and decision, so running ``run`` again while jobs are queued submits nothing twice.

Defaults per unit (cpus, memory, time) follow the source HPC pipelines; see route_resources and docs/SLURM.md.
"""
from __future__ import annotations

from collections import Counter
import contextlib
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys

from . import triage
from .inventory import Session, discover
from .processing_log import log_step
from .project import Project

VISIT_ROUTES = ("smri", "fmri", "dwi", "flair")

# Retry policy (port of the source pipelines' shared retry rule; site-specific parts left out).
FIXABLE_STATES = {"TIMEOUT", "PREEMPTED", "NODE_FAIL", "OUT_OF_MEMORY", "BOOT_FAIL", "DEADLINE", "CANCELLED",
                  "unknown"}
ALIVE_STATES = {"PENDING", "RUNNING", "REQUEUED", "CONFIGURING", "COMPLETING", "RESIZING", "SUSPENDED",
                "REQUEUE_HOLD", "REQUEUE_FED", "SIGNALING", "STAGE_OUT"}
MEMORY_LOG = re.compile(r"(out of memory|oom[- _]?kill|\bkilled\b|memoryerror|cannot allocate memory|"
                        r"brokenprocesspool)", re.I)
TIME_LOG = re.compile(r"due to time limit", re.I)
# Other causes a rerun fixes; "damaged stats file": a FreeSurfer table cut short by a kill (removed on resume).
FIXABLE_LOG = re.compile(r"(resource temporarily unavailable|preempt|node fail|damaged stats file)", re.I)
INFRA_LOG = re.compile(r"(input/output error|disk i/o error|errno 5\b|\[errno 5\]|errno 108|transport endpoint|"
                       r"stale file handle)", re.I)
ERROR_LINE = re.compile(r"(error|exception|traceback|killed|oom|out of memory|due to time limit|cancelled|no space|"
                        r"preempt|requeue)", re.I)
MAX_RETRIES = 3
RETRY_TIME_FACTOR = 2.0
RETRY_MEM_FACTOR = 1.5
MAX_RETRY_HOURS = 47.0
DEFAULT_MAX_CONCURRENT = 50
DEFAULT_MAX_ARRAY = 1000

# Per-unit defaults (cpus, memory GB, hours), from the source HPC pipelines:
#   fMRIPrep (sMRI and fMRI): 8 CPU, 64 GB, 20 h per session (fmriprep pipeline 01_fmriprep/submit_fmriprep.sh)
#   QSIPrep 8 CPU, 32 GB, 8 h; QSIRecon 8 CPU, 32 GB, 24 h; atlas SC 8 CPU, 64 GB, 3 h (qsiprep pipeline sbatch
#   headers); one DWI unit runs the steps its settings need one after the other, so their times add up.
#   LST-AI: 8 CPU, 24 GB, 16 h per session (flair pipeline 01_wmh/wmh_session.sbatch)
#   EEG: 1 CPU, 8 GB, 2 h per 8 subjects (eeg pipeline lib/common.sh, measured 3.5 min and 3.9 GB per subject);
#   on Slurm one array task runs EEG_SUBJECTS_PER_TASK subjects, so a task's time does not grow with the study.
ROUTE_DEFAULTS = {"smri": (8, 64, 20.0), "fmri": (8, 64, 20.0), "flair": (8, 24, 16.0), "eeg": (1, 8, 2.0),
                  "finish": (1, 8, 12.0)}
EXTENSION_DEFAULT = (4, 16, 24.0)
EEG_BLOCK_SUBJECTS = 8         # the EEG time default is ROUTE_DEFAULTS["eeg"] hours per this many subjects
EEG_SUBJECTS_PER_TASK = 8      # default of [slurm.eeg].subjects_per_task
EEG_UNITS = ".units"           # <output>/eeg/.units/<subject>.json: per-subject results of one EEG array task


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def choose_backend(project: Project) -> str:
    """local or slurm. auto: Slurm when sbatch is on PATH and this process is not already a Slurm job."""
    forced = os.environ.get("UNIFIEDNEUROPREP_BACKEND", "")
    backend = forced if forced in ("local", "slurm") else project.backend
    if backend != "auto":
        return backend
    return "slurm" if shutil.which("sbatch") and not os.environ.get("SLURM_JOB_ID") else "local"


def hours(value: str) -> float:
    """Slurm time ([D-]HH[:MM[:SS]] or minutes) -> hours."""
    text = str(value).strip()
    days = 0
    if "-" in text:
        day, text = text.split("-", 1)
        days = int(day)
        parts = [int(x) for x in text.split(":")]
        while len(parts) < 3:
            parts.append(0)
        return days * 24 + parts[0] + parts[1] / 60 + parts[2] / 3600
    parts = [int(x) for x in text.split(":")]
    if len(parts) == 1:
        return parts[0] / 60
    if len(parts) == 2:
        return parts[0] / 60 + parts[1] / 3600  # MM:SS
    return parts[0] + parts[1] / 60 + parts[2] / 3600


def format_hours(value: float) -> str:
    minutes = max(1, int(math.ceil(value * 60 - 1e-9)))
    return f"{minutes // 60:02d}:{minutes % 60:02d}:00"


def _route_override(project: Project, route: str) -> dict:
    value = project.slurm.get(route)
    return value if isinstance(value, dict) else {}


def _eeg_hours(subjects: int) -> float:
    return ROUTE_DEFAULTS["eeg"][2] * max(1, math.ceil(subjects / EEG_BLOCK_SUBJECTS))


def eeg_subjects_per_task(project: Project, max_hours: float | None = None) -> int:
    """Subjects one EEG array task processes: [slurm.eeg].subjects_per_task (default 8). When the partition's
    longest time (max_hours) is known and [slurm.eeg].time is not set, fewer subjects go into one task so that the
    derived time (2 h per 8 subjects) fits."""
    override = _route_override(project, "eeg")
    count = int(override.get("subjects_per_task", EEG_SUBJECTS_PER_TASK))
    if not max_hours or override.get("time") or _eeg_hours(count) <= max_hours:
        return count
    block_hours = ROUTE_DEFAULTS["eeg"][2]
    if max_hours >= block_hours:
        return max(1, int(max_hours // block_hours)) * EEG_BLOCK_SUBJECTS
    return max(1, int(max_hours * EEG_BLOCK_SUBJECTS / block_hours))


def route_resources(project: Project, route: str, eeg_subjects: int | None = None) -> tuple[int, float, str]:
    """(cpus, memory GB, time) of one unit of a route, or of the finish job; [slurm.<route>] overrides each value.

    EEG: one array task of eeg_subjects subjects (default [slurm.eeg].subjects_per_task)."""
    if route == "dwi":
        cpus, mem, time_h = 8, 32, 8.0
        if project.recon_spec:
            time_h += 24.0
        if project.dwi_connectomes:
            mem, time_h = 64, time_h + 3.0
    elif route == "eeg":
        cpus, mem, time_h = ROUTE_DEFAULTS["eeg"]
        if project.eeg_source:
            mem = 12  # 80 % usable must stay above the 8 GiB the source model needs
        time_h = _eeg_hours(eeg_subjects_per_task(project) if eeg_subjects is None else eeg_subjects)
    else:
        cpus, mem, time_h = ROUTE_DEFAULTS.get(route, EXTENSION_DEFAULT)
    override = _route_override(project, route)
    cpus = int(override.get("cpus", cpus))
    mem = float(override.get("mem_gb", mem))
    time_limit = override.get("time") or format_hours(time_h)
    return cpus, mem, time_limit


def parse_time_limit(text: str) -> float | None:
    """Hours of a Slurm time limit as sinfo prints it; None for infinite, n/a or anything unreadable."""
    text = text.strip()
    if not text or text.lower() in ("infinite", "unlimited", "n/a", "none"):
        return None
    try:
        return hours(text)
    except ValueError:
        return None


def partition_max_hours(project: Project) -> float | None:
    """Longest time one job may request: [slurm].max_time (also a cluster-profile key) when set, else the time
    limit sinfo reports for the configured partition(s) (the smallest of them, so the job fits wherever it starts)
    or the default partition. None when unknown. One read-only sinfo call, 15 s timeout."""
    if project.slurm.get("max_time"):
        return hours(project.slurm["max_time"])
    partitions = partition_text(project)
    try:
        result = _command(["sinfo", "-h", "-o", "%P|%l", *(["-p", partitions] if partitions else [])], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    limits = []
    for line in result.stdout.splitlines():
        name, _, limit = line.partition("|")
        if partitions or name.strip().endswith("*"):
            value = parse_time_limit(limit)
            if value:
                limits.append(value)
    return min(limits) if limits else None


def cap_time(time_limit: str, max_hours: float | None) -> str:
    """time_limit, at most max_hours (a request above the partition's limit is refused or never starts)."""
    if max_hours and hours(time_limit) > max_hours + 1e-9:
        return format_hours(max_hours)
    return time_limit


def task_resources(project: Project, route: str, max_hours: float | None = None) -> tuple[int, float, str]:
    """(cpus, memory GB, time) of one array task of a route: route_resources, EEG sized for the subjects one task
    holds, and the time capped at the partition's limit."""
    if route == "eeg":
        cpus, mem_gb, time_limit = route_resources(project, route, eeg_subjects_per_task(project, max_hours))
    else:
        cpus, mem_gb, time_limit = route_resources(project, route)
    return cpus, mem_gb, cap_time(time_limit, max_hours)


@dataclass(frozen=True)
class Unit:
    route: str
    subject: str = ""  # "" = the whole route (EEG, extensions)
    session: str = ""

    @property
    def id(self) -> str:
        return ":".join(part for part in (self.route, self.subject, self.session) if part)

    @property
    def tag(self) -> str:
        return f"{self.subject}_{self.session}" if self.session else (self.subject or self.route)

    @classmethod
    def parse(cls, text: str) -> "Unit":
        parts = text.split(":")
        if not 1 <= len(parts) <= 3 or not re.fullmatch(r"[a-z][a-z0-9_]*", parts[0]):
            raise ValueError(f"unit must be <route>[:sub-<label>[:ses-<label>]], not {text!r}")
        if len(parts) > 1 and not re.fullmatch(r"sub-[A-Za-z0-9]+", parts[1]):
            raise ValueError(f"invalid subject in unit {text!r}")
        if len(parts) > 2 and not re.fullmatch(r"ses-[A-Za-z0-9]+", parts[2]):
            raise ValueError(f"invalid session in unit {text!r}")
        return cls(*parts)


def eligible_rows(project: Project, route: str, rows: list[Session]) -> list[Session]:
    """Visits a built-in route can process (the same filters as the plan and the local runner)."""
    result = [row for row in rows if getattr(row, route, False) and
              (route not in ("fmri", "dwi", "flair") or row.smri)]
    if route == "fmri":
        result = [row for row in result if list((project.bids / row.participant_id / row.session_id / "func").glob(
            f"*_task-{project.fmri_task}_*bold.nii*"))]
    return result


def stage_units(project: Project, stage, rows: list[Session]) -> list[Unit]:
    """Work units of one ready plan stage; visits the plan left out are not units."""
    left = {(subject, session) for subject, session, *_ in stage.left_out}
    if stage.modality == "eeg":
        # One unit per subject; the array groups eeg_subjects_per_task of them into one task.
        keep = [row for row in rows if row.eeg and (row.participant_id, row.session_id) not in left]
        return [Unit("eeg", subject) for subject in dict.fromkeys(row.participant_id for row in keep)]
    if stage.modality not in VISIT_ROUTES:
        return [Unit(stage.modality)]
    keep = [row for row in eligible_rows(project, stage.modality, rows)
            if (row.participant_id, row.session_id) not in left]
    if stage.modality == "dwi":
        return [Unit("dwi", subject) for subject in dict.fromkeys(row.participant_id for row in keep)]
    return [Unit(stage.modality, row.participant_id, row.session_id) for row in keep]


def unit_rows(project: Project, unit: Unit, rows: list[Session]) -> list[Session]:
    eligible = eligible_rows(project, unit.route, rows)
    if unit.route in ("dwi", "eeg"):
        return [row for row in eligible if row.participant_id == unit.subject]
    return [row for row in eligible if (row.participant_id, row.session_id) == (unit.subject, unit.session)]


# ---------------------------------------------------------------- completion

def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _paths_unchanged(inputs: list) -> bool:
    """Every recorded [path, size, mtime_ns, ...] input still has that size and time."""
    for item in inputs:
        if isinstance(item, list) and len(item) >= 3 and isinstance(item[0], str) and item[0].startswith("/"):
            try:
                info = Path(item[0]).stat()
            except OSError:
                return False
            if [info.st_size, info.st_mtime_ns] != item[1:3]:
                return False
    return True


def _interrupted_steps(root: Path, tag: str) -> bool:
    """A step record of this visit or subject left 'running' or 'failed' (a kill or error after the main tool)."""
    for path in root.glob(f"qc/{tag}_*.json"):
        if _json(path).get("status") in ("running", "failed"):
            return True
    return False


def _eeg_complete(project: Project, rows: list[Session]) -> bool:
    import csv
    from .leftout import review_exclusions
    index = project.output / "eeg" / "index.csv"
    visits = [row for row in rows if row.eeg]
    excluded = review_exclusions(project, "eeg", visits)
    visits = [row for row in visits if (row.participant_id, row.session_id) not in excluded]
    if not visits:
        return True
    if not index.is_file():
        return False
    with index.open(newline="", encoding="utf-8") as stream:
        done = {(row.get("subject", ""), row.get("session") or "") for row in csv.DictReader(stream)
                if row.get("status") in ("success", "skipped", "rejected")}
    return all((row.participant_id, row.session_id) in done for row in visits)


def eeg_settings_key(project: Project) -> str:
    """Hash of the [eeg] settings that change EEG results (not threads, memory or the runtime)."""
    from .workflow import eeg_env
    env = eeg_env(project, 1, None)
    for key in ("EEG_THREADS", "EEG_MEMORY_MB", "EEG_RUNTIME", "EEG_IMAGE", "EEG_PYTHON", "RUN_DIR"):
        env.pop(key, None)
    return hashlib.sha256(json.dumps(env, sort_keys=True).encode()).hexdigest()[:16]


def _eeg_done_marker(project: Project, subject: str) -> Path:
    return state_dir(project) / "done" / "eeg" / f"{subject}.json"


def _eeg_subject_complete(project: Project, unit: Unit, rows: list[Session]) -> bool:
    """One EEG subject of a Slurm array: every visit (except reviewed exclusions) has a successful, skipped or
    rejected condition in the subject's result file, made for the current inputs and [eeg] settings. Subjects
    processed before (no marker) follow the route index, as the whole-route unit did."""
    import csv
    from .leftout import review_exclusions
    visits = [row for row in rows if row.eeg and row.participant_id == unit.subject]
    excluded = review_exclusions(project, "eeg", visits)
    visits = [row for row in visits if (row.participant_id, row.session_id) not in excluded]
    if not visits:
        return True
    marker = _json(_eeg_done_marker(project, unit.subject))
    if marker:
        if marker.get("signature") != unit_signature(project, unit) or \
                marker.get("settings") != eeg_settings_key(project):
            return False
        data = _json(project.output / "eeg" / EEG_UNITS / f"{unit.subject}.json")
        found = [row for items in (data.get("recordings") or {}).values() if isinstance(items, list)
                 for row in items if isinstance(row, dict)]
    else:
        index = project.output / "eeg" / "index.csv"
        if not index.is_file():
            return False
        with index.open(newline="", encoding="utf-8") as stream:
            found = [row for row in csv.DictReader(stream) if row.get("subject") == unit.subject]
    done = {(row.get("subject", ""), row.get("session") or "") for row in found
            if row.get("status") in ("success", "skipped", "rejected")}
    return all((row.participant_id, row.session_id) in done for row in visits)


def unit_signature(project: Project, unit: Unit) -> str:
    """Hash of the input files of a unit (names, sizes, times): a left-out unit with changed inputs runs again."""
    bids = project.bids
    folders: list[Path] = []
    if unit.subject:
        folders.append(bids / unit.subject / unit.session if unit.session else bids / unit.subject)
    else:
        folders.extend(path for path in bids.glob("sub-*") if path.is_dir())
    items = []
    for folder in folders:
        for root, _, names in os.walk(folder):
            for name in names:
                path = Path(root, name)
                with contextlib.suppress(OSError):
                    info = path.stat()
                    items.append((str(path), info.st_size, info.st_mtime_ns))
    for path in bids.glob("*.json"):
        with contextlib.suppress(OSError):
            info = path.stat()
            items.append((str(path), info.st_size, info.st_mtime_ns))
    return hashlib.sha256(json.dumps(sorted(items)).encode()).hexdigest()[:16]


def unit_complete(project: Project, unit: Unit, rows: list[Session]) -> bool:
    """True when the unit's run records say complete for the current inputs and no step was left unfinished."""
    from .leftout import _processing_state
    route = unit.route
    if route == "eeg":
        return _eeg_subject_complete(project, unit, rows) if unit.subject else _eeg_complete(project, rows)
    if route not in VISIT_ROUTES:
        marker = _json(state_dir(project) / "done" / f"{route}.json")
        return marker.get("signature") == unit_signature(project, unit)
    visits = unit_rows(project, unit, rows)
    if not visits:
        return False
    root = project.output / route
    for row in visits:
        complete, _, _ = _processing_state(project, route, row.participant_id, row.session_id)
        if not complete or _interrupted_steps(root, _visit_tag(row.participant_id, row.session_id)):
            return False
    if route == "flair":
        record = _json(root / "qc" / f"{unit.tag}_flair.json")
        return _paths_unchanged(record.get("inputs", []))
    from .local import IMAGE_KEY, _subject_fingerprint
    image = project.images.get(IMAGE_KEY[route], "")
    if route == "dwi":
        sessions = tuple(sorted({row.session_id for row in visits}))
        record = _json(root / "qc" / f"{unit.subject}_dwi.json")
    else:
        sessions = (unit.session,)
        record = _json(root / "qc" / f"{unit.tag}_{route}.json")
    try:
        current = _subject_fingerprint(project, unit.subject, route, sessions, image)
    except OSError:
        return False
    return record.get("inputs", [])[:len(current)] == json.loads(json.dumps(current))


def _visit_tag(subject: str, session: str) -> str:
    return f"{subject}_{session}" if session else subject


# ---------------------------------------------------------------- registry

def state_dir(project: Project) -> Path:
    return project.output / ".unifiedneuroprep" / "slurm"


def slurm_logs_dir(project: Project) -> Path:
    """Job outputs (.out) of the arrays and finish jobs: <output>/logs/slurm/ (older runs: <state_dir>/logs/,
    found through the log path each attempt records)."""
    from .processing_log import logs_dir
    return logs_dir(project.output) / "slurm"


def status_report_path(project: Project) -> Path:
    from .processing_log import logs_dir
    return logs_dir(project.output) / "status_report.txt"


def _empty_state() -> dict:
    return {"version": 1, "project_file": "", "round": 0, "units": {}, "arrays": [], "finish": []}


def load_state(project: Project) -> dict:
    data = _json(state_dir(project) / "state.json")
    return data if data.get("version") == 1 else _empty_state()


def _write_atomic(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.part")
    temporary.write_text(text, encoding="utf-8")
    if mode is not None:
        temporary.chmod(mode)
    temporary.replace(path)


@contextlib.contextmanager
def locked_state(project: Project):
    """Read-modify-write of the registry under one exclusive file lock (submission, finish, cancel)."""
    folder = state_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "state.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load_state(project)
        try:
            yield state
        finally:
            # Saved even after an error: an array that was already submitted must stay in the registry.
            _write_atomic(folder / "state.json", json.dumps(state, indent=1, sort_keys=True) + "\n")


def left_out_reasons(project: Project, route: str) -> dict[tuple[str, str], tuple[str, str]]:
    """{(subject, session): (reason, evidence)} of units the finish job left out (session "" = whole subject)."""
    result = {}
    for record in load_state(project).get("units", {}).values():
        if record.get("route") == route and record.get("status") == "left_out" and record.get("subject"):
            result[(record["subject"], record.get("session", ""))] = (record.get("reason", "left out"),
                                                                     record.get("evidence", ""))
    return result


# ---------------------------------------------------------------- Slurm commands

def _command(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _user() -> str:
    import getpass
    return os.environ.get("USER") or getpass.getuser()


def _expand(spec: str) -> set[int]:
    """Array task indices of a squeue/sacct range such as [1-5,7,9-13:2%10]."""
    result: set[int] = set()
    for part in spec.strip("[]").split("%")[0].split(","):
        if not part:
            continue
        step = 1
        if ":" in part:
            part, step_text = part.split(":", 1)
            step = int(step_text)
        if "-" in part:
            first, last = part.split("-", 1)
            result.update(range(int(first), int(last) + 1, step))
        else:
            result.add(int(part))
    return result


def alive_jobs() -> dict[str, dict]:
    """{job id: {"state": state of a plain job, "tasks": {index: state}}} of this user's queued and running jobs.

    One squeue call. Raises RuntimeError when squeue fails, so nothing is submitted on a scheduler hiccup.
    """
    try:
        result = _command(["squeue", "-h", "-u", _user(), "-o", "%i|%T"])
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"squeue failed ({exc}); nothing was submitted or changed") from exc
    if result.returncode:
        raise RuntimeError(f"squeue failed ({result.stderr.strip()}); nothing was submitted or changed")
    alive: dict[str, dict] = {}
    for line in result.stdout.splitlines():
        if "|" not in line:
            continue
        job, state = (field.strip() for field in line.split("|", 1))
        base, _, task = job.partition("_")
        entry = alive.setdefault(base, {"state": "", "tasks": {}})
        if not task:
            entry["state"] = state
        else:
            for index in _expand(task):
                entry["tasks"][index] = state
    return alive


def attempt_state(alive: dict[str, dict], attempt: dict) -> str | None:
    """Queue state of one recorded array task, None when it is no longer queued or running."""
    entry = alive.get(str(attempt.get("array", "")))
    if not entry:
        return None
    return entry["tasks"].get(int(attempt.get("task", 0))) or entry["state"] or None


def sacct_states(jobs: list[str]) -> dict[str, str]:
    """{"<array>_<task>": state} of the last attempt of every task; {} when accounting is unavailable."""
    jobs = sorted({job for job in jobs if job})
    if not jobs:
        return {}
    try:
        result = _command(["sacct", "-X", "-n", "-P", "-j", ",".join(jobs), "-o", "JobID,State"])
    except (OSError, subprocess.TimeoutExpired):
        return {}
    states = {}
    for line in result.stdout.splitlines():
        fields = line.split("|")
        if len(fields) < 2 or "_" not in fields[0]:
            continue
        state = fields[1].split()[0] if fields[1].split() else "unknown"
        base, _, task = fields[0].partition("_")
        if "[" not in task:
            states[fields[0]] = state
            continue
        # Tasks of an array that never started are ONE record "<job>_[12-13,15-400%400]" (PENDING). Skipping it
        # would leave them without a state ("unknown" = no Slurm record) and a finish job could retry queued tasks.
        try:
            indices = _expand(task)
        except ValueError:
            continue
        for index in indices:
            states.setdefault(f"{base}_{index}", state)
    return states


# Slurm states of a job that waits in the queue and runs nothing: a task preempted and requeued after it took a
# unit lock is PENDING again but still named in the lock.
QUEUE_WAIT_STATES = frozenset({"PENDING", "REQUEUED", "REQUEUE_HOLD", "REQUEUE_FED"})


def _job_alive(job: str) -> bool:
    """A lock owner is alive while it is running (or suspended / completing), not while it only waits in the queue.

    A requeued task keeps its job id in the lock but runs nothing until it gets a node again; counting it as the owner
    left its unit to a busy queue while other tasks had free slots. When it starts again it finds the new owner and
    leaves the unit; its own requeue still takes its lock back (owner == itself, see unit_lock). A failing squeue
    counts as alive (never steal on a hiccup); an unknown job id is gone.
    """
    if job.startswith("pid:"):
        _, host, pid = job.split(":", 2)
        if host != socket.gethostname():
            return True
        try:
            os.kill(int(pid), 0)
            return True
        except ProcessLookupError:
            return False
        except (PermissionError, ValueError):
            return True
    try:
        result = _command(["squeue", "-h", "-j", job, "-o", "%A %T"], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return True
    if result.returncode:
        return "invalid job id" not in (result.stderr + result.stdout).lower()
    for line in result.stdout.splitlines():
        fields = line.split()
        if fields and fields[0] == job and (len(fields) < 2 or fields[1] not in QUEUE_WAIT_STATES):
            return True
    return False


def _sbatch(args: list[str]) -> str:
    try:
        result = _command(["sbatch", "--parsable", *args], timeout=300)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"sbatch failed: {exc}") from exc
    job = result.stdout.strip().split(";")[0]
    if result.returncode or not job.isdigit():
        raise RuntimeError("sbatch refused the job: " + (result.stderr.strip() or result.stdout.strip() or "no job id"))
    return job


def partition_text(project: Project) -> str:
    """[slurm].partition as sbatch takes it: one name or a comma list (Slurm starts the job where it can first)."""
    value = project.slurm.get("partition") or ""
    return ",".join(value) if isinstance(value, list) else str(value)


def _site_args(project: Project) -> list[str]:
    values = {"account": project.slurm.get("account"), "partition": partition_text(project),
              "qos": project.slurm.get("qos"), "constraint": project.slurm.get("constraint")}
    args = [f"--{key}={value}" for key, value in values.items() if value]
    if project.slurm.get("requeue", True):
        args.append("--requeue")  # a preempted or failed-node task goes back to the queue (lab default)
    return args + list(project.slurm.get("extra_args", []))


def job_prefix(project: Project) -> str:
    return f"unp-{project.name}-" + hashlib.sha256(str(project.output).encode()).hexdigest()[:6]


# ---------------------------------------------------------------- job scripts

def _repo() -> Path:
    return Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()


def _script_text(project: Project, config: Path, kind: str) -> str:
    """Text of the task or finish script of this project."""
    repo = _repo()
    setup = "\n".join(project.slurm.get("setup", []))
    # [slurm].setup runs before strict mode: environment-module functions often use unset variables.
    head = ("#!/usr/bin/env bash\n# Generated by UnifiedNeuroPrep; one Slurm job of this project.\n"
            + (setup + "\n" if setup else "") + "set -euo pipefail\n" +
            f"export PYTHONPATH={shlex.quote(str(repo / 'src'))}${{PYTHONPATH:+:$PYTHONPATH}}\n"
            f"export UNIFIEDNEUROPREP_HOME={shlex.quote(str(repo))}\n"
            f"PY={shlex.quote(sys.executable)}\nCONFIG={shlex.quote(str(config))}\n")
    if kind == "task":
        body = ('tasks=$1\nline=$(sed -n "${SLURM_ARRAY_TASK_ID}p" "$tasks")\n'
                '[ -n "$line" ] || { echo "no line ${SLURM_ARRAY_TASK_ID} in $tasks" >&2; exit 1; }\n'
                "unit=$(printf '%s' \"$line\" | cut -f1)\nclean=$(printf '%s\\n' \"$line\" | cut -s -f2)\n"
                'echo "[$(date "+%F %T")] host=$(hostname) job=${SLURM_JOB_ID:-} unit=$unit"\n'
                'if [ "$clean" = clean ]; then\n'
                '  exec "$PY" -m unifiedneuroprep.cli run "$CONFIG" --unit "$unit" --clean-work\nfi\n'
                'exec "$PY" -m unifiedneuroprep.cli run "$CONFIG" --unit "$unit"\n')
    else:
        body = 'exec "$PY" -m unifiedneuroprep.cli run "$CONFIG" --finish\n'
    return head + body


def _script(project: Project, config: Path, kind: str, folder: Path | None = None) -> Path:
    """Write the task or finish script (regenerated at every submission; a dry run writes into its own folder)."""
    path = (folder or state_dir(project) / "jobs") / f"{kind}.sh"
    _write_atomic(path, _script_text(project, config, kind), 0o755)
    return path


def _mem_arg(mem_gb: float) -> str:
    return f"{int(math.ceil(mem_gb - 1e-9))}G"


def _array_args(project: Project, route: str, count: int, cpus: int, mem_gb: float, time_limit: str,
                round_number: int, script: Path, tasks: Path) -> list[str]:
    """sbatch options of one job array (one task per line of the task list)."""
    concurrent = int(project.slurm.get("max_concurrent", DEFAULT_MAX_CONCURRENT))
    logs = slurm_logs_dir(project)
    return [f"--job-name={job_prefix(project)}-{route}", f"--array=1-{count}%{min(concurrent, count)}",
            f"--cpus-per-task={cpus}", f"--mem={_mem_arg(mem_gb)}", f"--time={time_limit}",
            f"--output={logs}/{route}_r{round_number}_%A_%a.out", *_site_args(project), str(script), str(tasks)]


def _finish_args(project: Project, arrays: list[str], round_number: int, script: Path,
                 max_hours: float | None = None) -> list[str]:
    cpus, mem_gb, time_limit = task_resources(project, "finish", max_hours)
    return [f"--job-name={job_prefix(project)}-finish", "--dependency=afterany:" + ":".join(arrays),
            f"--cpus-per-task={cpus}", f"--mem={_mem_arg(mem_gb)}", f"--time={time_limit}",
            f"--output={slurm_logs_dir(project)}/finish_r{round_number}_%j.out", *_site_args(project), str(script)]


def _task_groups(project: Project, route: str, items: list[tuple[Unit, bool]],
                 max_hours: float | None = None) -> list[list[tuple[Unit, bool]]]:
    """Units per array task: one each, except EEG subjects, eeg_subjects_per_task of them per task."""
    if route == "eeg" and items and all(unit.subject for unit, _ in items):
        size = eeg_subjects_per_task(project, max_hours)
        return [items[start:start + size] for start in range(0, len(items), size)]
    return [[item] for item in items]


def _task_lines(groups: list[list[tuple[Unit, bool]]]) -> str:
    """One line per task: comma-separated unit ids, a tab, then "clean" when a work folder is dropped first."""
    return "".join(",".join(unit.id for unit, _ in group) + "\t" +
                   ("clean" if any(clean for _, clean in group) else "") + "\n" for group in groups)


def _submit_arrays(project: Project, config: Path, state: dict, route: str,
                   groups: list[list[tuple[Unit, bool]]], cpus: int, mem_gb: float, time_limit: str,
                   round_number: int) -> tuple[list[str], list[tuple[Unit, bool]], str]:
    """Submit task groups of one route and one resource size as arrays (split at max_array_size).

    Returns (accepted array ids, units not submitted, sbatch's refusal). After a refusal the remaining arrays of
    this call are not tried (a submit limit refuses them too); accepted arrays are recorded as usual."""
    folder = state_dir(project)
    script = _script(project, config, "task")
    limit = int(project.slurm.get("max_array_size", DEFAULT_MAX_ARRAY))
    jobs: list[str] = []
    for start in range(0, len(groups), limit):
        chunk = groups[start:start + limit]
        number = len(state["arrays"]) + 1
        tasks = folder / "tasks" / f"{route}_r{round_number}_{number}.tsv"
        _write_atomic(tasks, _task_lines(chunk))
        logs = slurm_logs_dir(project)
        logs.mkdir(parents=True, exist_ok=True)
        try:
            job = _sbatch(_array_args(project, route, len(chunk), cpus, mem_gb, time_limit, round_number, script,
                                      tasks))
        except RuntimeError as exc:
            refused = [item for group in groups[start:] for item in group]
            return jobs, refused, str(exc)
        jobs.append(job)
        state["arrays"].append({"job": job, "route": route, "round": round_number, "tasks": str(tasks),
                                "count": len(chunk), "cpus": cpus, "mem_gb": mem_gb, "time": time_limit,
                                "submitted_at": _now()})
        for index, group in enumerate(chunk, 1):
            for unit, clean in group:
                record = state["units"].setdefault(unit.id, {"route": unit.route, "subject": unit.subject,
                                                             "session": unit.session, "attempts": [],
                                                             "retries": 0})
                record["attempts"].append({"array": job, "task": index, "round": round_number, "cpus": cpus,
                                           "mem_gb": mem_gb, "time": time_limit, "clean": clean,
                                           "log": str(logs / f"{route}_r{round_number}_{job}_{index}.out"),
                                           "decision": None})
                record.update(status="submitted", reason="", evidence="")
    return jobs, [], ""


def _orphan_arrays(state: dict, alive: dict) -> list[str]:
    """Queued or running arrays of this project that no queued or running finish job waits for (their finish job
    was refused, or never submitted by an older version)."""
    covered = {job for item in state.get("finish", []) if item["job"] in alive for job in item.get("after", [])}
    return [item["job"] for item in state.get("arrays", []) if item["job"] in alive and item["job"] not in covered]


def _submit_finish(project: Project, config: Path, state: dict, arrays: list[str], round_number: int,
                   max_hours: float | None = None) -> str:
    slurm_logs_dir(project).mkdir(parents=True, exist_ok=True)
    job = _sbatch(_finish_args(project, arrays, round_number, _script(project, config, "finish"), max_hours))
    state["finish"].append({"job": job, "round": round_number, "after": arrays, "submitted_at": _now()})
    return job


def _next_size(project: Project, route: str, record: dict | None,
               max_hours: float | None = None) -> tuple[int, float, str]:
    """Resources of a unit's next attempt: the route default, or a larger size an earlier retry needed (time
    capped at the partition's limit)."""
    cpus, mem_gb, time_limit = task_resources(project, route, max_hours)
    if record and record.get("attempts"):
        last = record["attempts"][-1]
        mem_gb = max(mem_gb, float(last.get("next_mem_gb", last.get("mem_gb", mem_gb))))
        last_time = last.get("next_time", last.get("time", time_limit))
        if hours(last_time) > hours(time_limit):
            time_limit = cap_time(last_time, max_hours)
    return cpus, mem_gb, time_limit


# ---------------------------------------------------------------- submission

def _log_submitted(project: Project, route: str, pending: int, jobs: list[str], groups: dict, counts: dict,
                   tasks: int = 0, refused: int = 0, error: str = "") -> None:
    """Processing-log entry of one route's submission: units, arrays, resources, what was skipped or refused."""
    from .processing_log import MAIN_STEP
    unit = "subject" if route in ("dwi", "eeg") else "visit" if route in VISIT_ROUTES else "route unit"
    details = []
    if jobs:
        sizes = "; ".join(f"{len(items)} x {cpus} CPU, {_mem_arg(mem)}, {time}"
                          for (cpus, mem, time), items in groups.items())
        per_task = f"in {tasks} task(s)" if tasks and tasks != pending - refused else "one task each"
        details.append(f"{pending - refused} {unit}(s), {per_task} (job array {', '.join(jobs)}; {sizes})")
    if refused:
        details.append(f"{refused} {unit}(s) not submitted, sbatch refused: {error[:300]}; the next ./run.sh run "
                       "submits them")
    details.append(f"{counts['complete']} complete, {counts['queued']} already queued or running, "
                   f"{counts['left_out']} left out earlier (see {project.output / route / 'left_out.tsv'})")
    log_step(project, route, MAIN_STEP.get(route, "extension"), "submitted" if jobs else
             ("warning" if refused else "info"), details if jobs or refused else ["nothing new to submit", *details])


_LABEL = re.compile(r"(?:(?P<route>[a-z][a-z0-9_]*):)?(?P<subject>sub-[A-Za-z0-9]+)"
                    r"(?:[:_/](?P<session>ses-[A-Za-z0-9]+))?")


@dataclass(frozen=True)
class RetrySelection:
    """Which left-out units ``run --retry-failed`` resubmits: routes and unit labels (empty = all of them).

    A label is a subject (sub-01: all of its units), a visit (sub-01_ses-1, sub-01:ses-1 or sub-01/ses-1) or a
    unit id (fmri:sub-01:ses-1); a session label also selects the subject unit of DWI and EEG."""
    routes: tuple[str, ...] = ()
    labels: tuple[tuple[str, str, str], ...] = ()  # (route or "", subject, session or "")

    @classmethod
    def build(cls, routes=(), labels=(), files=()) -> "RetrySelection":
        parsed = []
        texts = list(labels)
        for path in files:
            texts += read_label_file(Path(path))
        for text in texts:
            match = _LABEL.fullmatch(text.strip())
            if not match:
                raise ValueError(f"retry label must be sub-<label>[_ses-<label>] or <route>:sub-<label>[:ses-"
                                 f"<label>], not {text!r}")
            parsed.append((match["route"] or "", match["subject"], match["session"] or ""))
        for route in routes:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", route):
                raise ValueError(f"invalid route {route!r}")
        return cls(tuple(dict.fromkeys(routes)), tuple(dict.fromkeys(parsed)))

    def matches(self, unit: Unit) -> bool:
        if self.routes and unit.route not in self.routes:
            return False
        if not self.labels:
            return True
        return any((not route or route == unit.route) and subject == unit.subject and
                   (not session or not unit.session or session == unit.session)
                   for route, subject, session in self.labels)

    def describe(self) -> str:
        parts = []
        if self.routes:
            parts.append("routes " + ", ".join(self.routes))
        if self.labels:
            shown = [":".join(part for part in label if part) for label in self.labels[:5]]
            parts.append("units " + ", ".join(shown) + (f" (+{len(self.labels) - 5} more)"
                                                       if len(self.labels) > 5 else ""))
        return "; ".join(parts) or "all left-out units"


def read_label_file(path: Path) -> list[str]:
    """Unit labels from a file: one per line (# comments and blank lines skipped). A table such as left_out.tsv
    works too: a participant_id and an optional session_id column (header rows are skipped)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"cannot read retry file {path}: {exc.strerror or exc}") from exc
    labels = []
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = [field.strip() for field in re.split(r"[\t,]", line) if field.strip()]
        subject = next((field for field in fields if field.startswith("sub-") or ":sub-" in field), "")
        if not subject:
            continue  # a header row or a line without a subject
        session = next((field for field in fields if field.startswith("ses-")), "")
        labels.append(f"{subject}:{session}" if session and ":ses-" not in subject else subject)
    return labels


def _wants_retry(retry_failed, unit: Unit) -> bool:
    if isinstance(retry_failed, RetrySelection):
        return retry_failed.matches(unit)
    return bool(retry_failed)


def _route_groups(project: Project, state: dict, alive: dict, finish_waiting: bool, stage, rows: list[Session],
                  retry_failed, max_hours: float | None = None,
                  retried: list | None = None) -> tuple[dict[tuple, list[tuple[Unit, bool]]], dict[str, int]]:
    """Pending units of one ready stage grouped by resource size, and what was skipped (complete, queued, left
    out). Updates the unit records in state (the dry run passes a copy). retry_failed: True (every left-out
    unit), False, or a RetrySelection; the left-out units it brings back are appended to retried."""
    route = stage.modality
    counts = {"complete": 0, "queued": 0, "left_out": 0}
    groups: dict[tuple, list[tuple[Unit, bool]]] = {}
    for unit in stage_units(project, stage, rows):
        record = state["units"].get(unit.id)
        attempts = record.get("attempts", []) if record else []
        if attempts and (attempt_state(alive, attempts[-1]) or
                         (finish_waiting and attempts[-1].get("decision") is None)):
            counts["queued"] += 1  # queued, running, or ended and waiting for the finish job's decision
            continue
        if unit_complete(project, unit, rows):
            counts["complete"] += 1
            if record:
                record.update(status="complete", reason="", evidence="")
            continue
        if record and record.get("status") == "left_out" and \
                record.get("signature") == unit_signature(project, unit):
            if not _wants_retry(retry_failed, unit):
                counts["left_out"] += 1
                continue
            if retried is not None:
                retried.append(unit.id)
        if attempts and attempts[-1].get("decision") is None:
            attempts[-1]["decision"] = "ended_unclassified"
        clean = bool(attempts and attempts[-1].get("decision") == "retry_clean")
        groups.setdefault(_next_size(project, route, record, max_hours), []).append((unit, clean))
    return groups, counts


def _check_selection(project: Project, retry_failed, out) -> None:
    if isinstance(retry_failed, RetrySelection):
        unknown = [route for route in retry_failed.routes if route not in project.modalities]
        if unknown:
            raise ValueError(f"--retry-route {', '.join(unknown)} is not in [project].modalities "
                             f"({', '.join(project.modalities)})")
        out(f"Retrying left-out units of: {retry_failed.describe()}")


def submit_project(project: Project, config: Path, stages: list, rows: list[Session], *,
                   retry_failed=False, shareable: bool = False, out=print) -> dict[str, list[str]]:
    """Submit every pending unit of the ready stages; returns {route: [array job ids]} plus "finish" (the finish
    job), and "not_submitted" (unit ids sbatch refused) when a submission was refused part-way.

    retry_failed: True resubmits every left-out unit, a RetrySelection only the selected ones.
    shareable: the finish job writes shareable packages (``all --shareable``); the latest submission that
    submits arrays decides.

    A refusal (for example a submit limit) never loses the accepted arrays: the finish job is still submitted for
    them, and the refused units are recorded as not submitted, so the next ``run`` submits exactly those (with
    their own finish job). Queued arrays without a live finish job (its submission was refused) get one."""
    from .anat_view import prepare_anat_view
    ready = [stage for stage in stages if stage.status == "ready"]
    _check_selection(project, retry_failed, out)
    submitted: dict[str, list[str]] = {}
    refused_units: list[str] = []
    refusals: list[str] = []
    retried: list[str] = []
    with locked_state(project) as state:
        state["project_file"] = str(config)
        alive = alive_jobs()
        finish_waiting = any(item["job"] in alive for item in state.get("finish", []))
        round_number = int(state.get("round", 0)) + (1 if state["arrays"] else 0)
        max_hours = partition_max_hours(project)
        for stage in ready:
            route = stage.modality
            groups, counts = _route_groups(project, state, alive, finish_waiting, stage, rows, retry_failed,
                                           max_hours, retried)
            if route == "smri" and groups:
                # One shared T1w view for every sMRI task, made once here instead of by concurrent tasks.
                prepare_anat_view(project.bids, project.output / "smri" / "anat_bids")
            jobs, refused, error, tasks = [], [], "", 0
            for (cpus, mem_gb, time_limit), items in groups.items():
                task_groups = _task_groups(project, route, items, max_hours)
                accepted, not_sent, why = _submit_arrays(project, config, state, route, task_groups, cpus, mem_gb,
                                                         time_limit, round_number)
                jobs += accepted
                tasks += len(task_groups)
                if not_sent:
                    refused += not_sent
                    error = why
                    tasks -= len(_task_groups(project, route, not_sent, max_hours))
            for unit, _ in refused:
                record = state["units"].setdefault(unit.id, {"route": unit.route, "subject": unit.subject,
                                                             "session": unit.session, "attempts": [],
                                                             "retries": 0})
                record.update(status="not_submitted", evidence="",
                              reason=f"not submitted: {error}; the next ./run.sh run submits it"[:1000])
                refused_units.append(unit.id)
            if refused:
                refusals.append(f"{route}: {len(refused)} unit(s): {error}")
            if jobs:
                submitted[route] = jobs
            pending = sum(len(items) for items in groups.values())
            _log_submitted(project, route, pending, jobs, groups, counts, tasks, len(refused), error)
            out(f"{route:6} {pending - len(refused)} unit(s) submitted" +
                (f" in {tasks} task(s)" if jobs and tasks != pending - len(refused) else "") +
                (f" (array {', '.join(jobs)})" if jobs else "") +
                (f"; {len(refused)} NOT submitted (sbatch refused)" if refused else "") +
                f"; {counts['complete']} complete; {counts['queued']} already queued or running; "
                f"{counts['left_out']} left out earlier (see {project.output / route / 'left_out.tsv'})")
        arrays = [job for jobs in submitted.values() for job in jobs]
        orphans = _orphan_arrays(state, alive)
        finish_error = ""
        if arrays or orphans:
            if arrays:
                state["round"] = round_number
                state["package_shareable"] = bool(shareable)  # read by the finish job when it writes the packages
            finish_round = round_number if arrays else int(state.get("round", 0))
            try:
                finish = _submit_finish(project, config, state, arrays + orphans, finish_round, max_hours)
            except RuntimeError as exc:
                finish_error = str(exc)
            else:
                submitted["finish"] = [finish]
                details = [f"{len(arrays)} job array(s) {', '.join(arrays) or '-'}, round {finish_round}"]
                if orphans:
                    details.append(f"also waits for queued array(s) {', '.join(orphans)} that had no finish job")
                details += [f"finish job {finish} starts when they have ended: retries, QC, packages, status report",
                            f"registry: {state_dir(project) / 'state.json'}; job outputs: {slurm_logs_dir(project)}",
                            f"progress: ./run.sh status {config}"]
                log_step(project, "all", "slurm", "submitted", details)
                out(f"finish job {finish} runs after these arrays"
                    + (f" (and the earlier array(s) {', '.join(orphans)} that had no finish job)" if orphans else "")
                    + ": retries, QC, packages and the status report.")
        elif not refused_units:
            out("Nothing new to submit." + (" Jobs of this project are still queued or running; "
                                             "see ./run.sh status." if _project_alive(state, alive) else ""))
        if retried:
            out(f"{len(retried)} left-out unit(s) resubmitted by --retry-failed")
        elif isinstance(retry_failed, RetrySelection):
            out("--retry-failed: no left-out unit matched the selection; left-out units stay out")
        if refused_units or finish_error:
            problems = [f"sbatch refused {item}" for item in refusals]
            if finish_error:
                problems.append(f"sbatch refused the finish job: {finish_error}")
            advice = (f"Accepted arrays ({', '.join(arrays + orphans)}) stay queued and are never submitted twice. "
                      if arrays or orphans else "")
            if refused_units:
                advice += (f"{len(refused_units)} unit(s) were recorded as not submitted. ")
            advice += (f"When there is room under the limit, run ./run.sh run {config} again: it submits "
                       + ("only the units not submitted" if refused_units else "nothing twice")
                       + (" and a finish job for the arrays that have none" if finish_error else
                          ", with their own finish job") + ".")
            for line in problems:
                out(f"WARNING: {line}")
            out(advice)
            log_step(project, "all", "slurm", "warning", [*problems, advice])
            if refused_units:
                submitted["not_submitted"] = refused_units
            if finish_error:
                submitted["finish_refused"] = [finish_error[:300]]
    return submitted


def _shell_command(args: list[str]) -> str:
    """sbatch command line for submit.sh; a --dependency on earlier arrays keeps its ${variables} unquoted."""
    return "sbatch --parsable " + " ".join(item if item.startswith("--dependency=") else shlex.quote(item)
                                           for item in args)


def dry_run_dir(project: Project) -> Path:
    return state_dir(project) / "dry_run"


def render_project(project: Project, config: Path, stages: list, rows: list[Session], *,
                   retry_failed=False, out=print) -> dict:
    """``./run.sh run --dry-run``: write the job scripts, task lists and sbatch commands that ``run`` would submit
    into <output>/.unifiedneuroprep/slurm/dry_run/ and print a summary. Nothing is submitted and the registry is
    not changed; squeue is asked once (read-only) so units already queued are not counted again."""
    import copy
    folder = dry_run_dir(project)
    if folder.is_dir():
        shutil.rmtree(folder)  # only the previous dry run of this project
    folder.mkdir(parents=True)
    _check_selection(project, retry_failed, out)
    state = copy.deepcopy(load_state(project))
    note = ""
    try:
        alive = alive_jobs()
    except RuntimeError as exc:
        alive, note = {}, f"queue not checked ({exc.__cause__ or exc})"
    finish_waiting = any(item["job"] in alive for item in state.get("finish", []))
    round_number = int(state.get("round", 0)) + (1 if state["arrays"] else 0)
    task_script = _script(project, config, "task", folder / "jobs")
    finish_script = _script(project, config, "finish", folder / "jobs")
    limit = int(project.slurm.get("max_array_size", DEFAULT_MAX_ARRAY))
    max_hours = partition_max_hours(project)
    arrays: list[dict] = []
    routes: list[dict] = []
    for stage in (item for item in stages if item.status == "ready"):
        groups, counts = _route_groups(project, state, alive, finish_waiting, stage, rows, retry_failed, max_hours)
        pending = 0
        for (cpus, mem_gb, time_limit), items in groups.items():
            task_groups = _task_groups(project, stage.modality, items, max_hours)
            for start in range(0, len(task_groups), limit):
                chunk = task_groups[start:start + limit]
                number = len(arrays) + 1
                tasks = folder / "tasks" / f"{stage.modality}_r{round_number}_{number}.tsv"
                _write_atomic(tasks, _task_lines(chunk))
                args = _array_args(project, stage.modality, len(chunk), cpus, mem_gb, time_limit, round_number,
                                   task_script, tasks)
                units = sum(len(group) for group in chunk)
                arrays.append({"name": f"array{number}", "route": stage.modality, "tasks": len(chunk),
                               "units": units, "cpus": cpus, "mem": _mem_arg(mem_gb), "time": time_limit,
                               "task_list": str(tasks), "sbatch": args})
                pending += units
        routes.append({"route": stage.modality, "units": pending, **counts})
    orphans = _orphan_arrays(state, alive)
    finish = None
    lines = ["#!/usr/bin/env bash", "# UnifiedNeuroPrep dry run: the sbatch commands ./run.sh run would use now.",
             "# For review only. ./run.sh run submits these itself and records them in the registry; running this",
             "# file instead would bypass the registry, the retries and the duplicate check.", "set -euo pipefail"]
    for item in arrays:
        lines += [f"{item['name']}=$({_shell_command(item['sbatch'])})", f"{item['name']}=${{{item['name']}%%;*}}"]
    if arrays or orphans:
        args = _finish_args(project, ["${%s}" % item["name"] for item in arrays] + orphans, round_number,
                            finish_script, max_hours)
        cpus, mem_gb, time_limit = task_resources(project, "finish", max_hours)
        finish = {"cpus": cpus, "mem": _mem_arg(mem_gb), "time": time_limit,
                  "after": [item["name"] for item in arrays] + orphans, "sbatch": args}
        lines.append(f"finish=$({_shell_command(args)})")
    _write_atomic(folder / "submit.sh", "\n".join(lines) + "\n", 0o644)
    settings = {"profile": project.slurm.get("profile", ""), "account": project.slurm.get("account", ""),
                "partition": partition_text(project), "qos": project.slurm.get("qos", ""),
                "constraint": project.slurm.get("constraint", ""),
                "requeue": bool(project.slurm.get("requeue", True)),
                "extra_args": list(project.slurm.get("extra_args", [])),
                "setup": list(project.slurm.get("setup", [])),
                "max_concurrent": int(project.slurm.get("max_concurrent", DEFAULT_MAX_CONCURRENT)),
                "max_time_hours": max_hours}
    summary = {"dry_run": True, "folder": str(folder), "round": round_number, "routes": routes, "arrays": arrays,
               "finish": finish, "settings": settings, "note": note}
    _write_atomic(folder / "summary.json", json.dumps(summary, indent=1) + "\n")
    out(f"Dry run: nothing submitted. Job scripts, task lists and sbatch commands -> {folder}")
    if note:
        out(f"  note: {note}")
    for item in routes:
        out(f"  {item['route']:6} {item['units']} unit(s) to submit; {item['complete']} complete; "
            f"{item['queued']} already queued or running; {item['left_out']} left out earlier")
    if finish:
        out(f"  {'job':8} {'route':6} {'tasks':>5} {'cpus':>4} {'mem':>5} {'time':>9}  depends on")
        for item in arrays:
            out(f"  {item['name']:8} {item['route']:6} {item['tasks']:>5} {item['cpus']:>4} {item['mem']:>5} "
                f"{item['time']:>9}  -")
        out(f"  {'finish':8} {'all':6} {1:>5} {finish['cpus']:>4} {finish['mem']:>5} {finish['time']:>9}  "
            f"afterany: {', '.join(finish['after'])}")
    else:
        out("  Nothing would be submitted.")
    shown = [f"{key} {settings[key]}" for key in ("profile", "account", "partition", "qos", "constraint")
             if settings[key]]
    out("  Slurm: " + ("; ".join(shown) if shown else "cluster defaults (no account, partition or QOS set)")
        + f"; at most {settings['max_concurrent']} tasks per array at a time; requeue "
        + ("on" if settings["requeue"] else "off")
        + (f"; extra {' '.join(settings['extra_args'])}" if settings["extra_args"] else "")
        + (f"; longest job time {format_hours(max_hours)} (requests capped)" if max_hours else ""))
    if settings["setup"]:
        out(f"  setup lines run first in every job: {len(settings['setup'])} (see {folder / 'jobs' / 'task.sh'})")
    out(f"  Commands: {folder / 'submit.sh'}; check the settings with ./run.sh doctor {config}")
    return summary


def _project_alive(state: dict, alive: dict, *, arrays_only: bool = False, skip: str = "") -> list[str]:
    jobs = [item["job"] for item in state.get("arrays", [])]
    if not arrays_only:
        jobs += [item["job"] for item in state.get("finish", [])]
    return [job for job in jobs if job in alive and job != skip]


# ---------------------------------------------------------------- one unit inside its allocation

@contextlib.contextmanager
def unit_lock(project: Project, unit: Unit):
    """One lock per unit (a directory with the owner's job id); yields None when owned, else the live owner."""
    folder = state_dir(project) / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / re.sub(r"[^A-Za-z0-9_.-]", "_", unit.id)
    me = os.environ.get("SLURM_JOB_ID") or f"pid:{socket.gethostname()}:{os.getpid()}"
    busy = None
    with (folder / ".claim").open("a+") as claim:
        fcntl.flock(claim, fcntl.LOCK_EX)  # check and take in one step
        try:
            lock.mkdir()
        except FileExistsError:
            owner = (lock / "owner").read_text().strip() if (lock / "owner").is_file() else ""
            if owner and owner != me and _job_alive(owner):
                busy = owner
        if busy is None:
            _write_atomic(lock / "owner", me + "\n")
    if busy is not None:
        yield busy
        return
    try:
        yield None
    finally:
        with contextlib.suppress(OSError):
            if (lock / "owner").read_text().strip() == me:
                shutil.rmtree(lock)


def _log_offsets(project: Project, unit: Unit) -> dict[str, int]:
    logs = project.output / unit.route / "logs"
    pattern = f"{unit.subject}_*.log" if unit.route == "dwi" else (f"{unit.tag}_*.log" if unit.subject else "*.log")
    return {str(path): path.stat().st_size for path in logs.glob(pattern) if path.is_file()}


def log_scan(paths: dict[str, int], route: str = "") -> dict:
    """Scan log files from the given byte offsets (at most their last 4 MB): last error-like line, the
    rerun-fixable causes seen, and the best matching failure signature ("failure": id or None)."""
    found = {"hint": "", "memory": False, "time": False, "fixable": False, "infra": False, "failure": None}
    matches = []
    for name, offset in paths.items():
        if not name:
            continue
        text = triage.read_tail(name, offset)
        matches.append(triage.classify(text, route))
        for line in text.splitlines():
            if ERROR_LINE.search(line):
                found["hint"] = line.strip()[:300]
            found["memory"] |= bool(MEMORY_LOG.search(line))
            found["time"] |= bool(TIME_LOG.search(line))
            found["fixable"] |= bool(FIXABLE_LOG.search(line))
            found["infra"] |= bool(INFRA_LOG.search(line))
    signature = triage.best(*matches)
    found["failure"] = signature.id if signature else None
    return found


def _attempt_file(project: Project) -> Path | None:
    array, task = os.environ.get("SLURM_ARRAY_JOB_ID"), os.environ.get("SLURM_ARRAY_TASK_ID")
    return state_dir(project) / "attempts" / f"{array}_{task}.json" if array and task else None


def _run_eeg_subjects(project: Project, units: list[Unit]) -> int:
    """pipelines/eeg/generic/run_local.sh for these subjects only (EEG_PARTICIPANTS); exit code of the script."""
    from .local import requirements, resources
    from .workflow import eeg_env
    missing, _ = requirements(project, "eeg")
    if missing:
        raise ValueError("local requirements missing: " + ", ".join(missing))
    threads, memory_mb = resources(project)
    output = project.output / "eeg"
    output.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **eeg_env(project, threads, memory_mb),
           "EEG_PARTICIPANTS": ",".join(unit.subject for unit in units)}
    entry = _repo() / "pipelines/eeg/generic/run_local.sh"
    return subprocess.run(["bash", str(entry), str(project.bids), str(output), project.name], env=env).returncode


def _eeg_unit_problem(project: Project, subject: str) -> str:
    """Errors of one subject's failed EEG recordings (from its result file), for the finish job."""
    data = _json(project.output / "eeg" / EEG_UNITS / f"{subject}.json")
    errors = [f"{row.get('recording', '')} {row.get('condition', '')}: {row.get('error') or row.get('status')}"
              for items in (data.get("recordings") or {}).values() if isinstance(items, list)
              for row in items if isinstance(row, dict) and row.get("status") not in ("success", "skipped",
                                                                                     "rejected")]
    return "; ".join(errors)[:1500] or f"no EEG result for {subject}"


def _run_eeg_task(project: Project, units: list[Unit], record, out) -> int:
    """One EEG array task: lock every subject, skip complete or busy ones, run the rest in ONE call, then mark the
    subjects whose result files this call wrote (done marker: inputs and [eeg] settings)."""
    from .extensions import load_extensions
    rows = discover(project.bids, load_extensions(_repo()))
    statuses: dict[str, dict] = {}
    with contextlib.ExitStack() as stack:
        todo = []
        for unit in units:
            owner = stack.enter_context(unit_lock(project, unit))
            if owner:
                out(f"{unit.id} is being processed by live job {owner}; nothing to do")
                statuses[unit.id] = {"status": "busy", "owner": owner}
            elif unit_complete(project, unit, rows):
                out(f"{unit.id} is already complete")
                statuses[unit.id] = {"status": "complete"}
            else:
                todo.append(unit)
        error = ""
        if todo:
            files = {unit.subject: project.output / "eeg" / EEG_UNITS / f"{unit.subject}.json" for unit in todo}
            before = {subject: path.stat().st_mtime_ns if path.is_file() else None for subject, path in files.items()}
            try:
                code = _run_eeg_subjects(project, todo)
                if code not in (0, 1):  # 1 = some recording failed (judged per subject below)
                    error = f"EEG script exited with code {code}"
            except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
                error = str(exc)
            for unit in todo:
                path = files[unit.subject]
                if path.is_file() and path.stat().st_mtime_ns != before[unit.subject]:
                    _write_atomic(_eeg_done_marker(project, unit.subject), json.dumps(
                        {"signature": unit_signature(project, unit), "settings": eeg_settings_key(project),
                         "at": _now()}) + "\n")
                if unit_complete(project, unit, rows):
                    statuses[unit.id] = {"status": "complete"}
                    out(f"{unit.id} complete")
                else:
                    problem = error or _eeg_unit_problem(project, unit.subject)
                    statuses[unit.id] = {"status": "failed", "error": problem}
                    print(f"unifiedneuroprep: {unit.id} failed: {problem}", file=sys.stderr, flush=True)
    failed = [uid for uid, item in statuses.items() if item["status"] == "failed"]
    record(status="failed" if failed else "complete", units=statuses,
           **({"error": statuses[failed[0]]["error"]} if failed else {}))
    return 1 if failed else 0


def run_unit(project: Project, config: Path, text: str, *, clean_work: bool = False, out=print) -> int:
    """Run exactly one unit with the local code (inside a Slurm task, or by hand); idempotent and locked.

    text: one unit id, or several comma-separated EEG subject units (one EEG array task)."""
    from dataclasses import replace as _replace
    from .extensions import load_extensions
    from .local import run_stage, unit_work_folders, work_directory
    from .workflow import make_plan, submit
    os.environ["UNIFIEDNEUROPREP_IN_UNIT"] = "1"
    units = [Unit.parse(part) for part in text.split(",") if part.strip()]
    if not units:
        raise ValueError("no unit given")
    unit = units[0]
    if unit.route not in project.modalities:
        raise ValueError(f"route {unit.route} is not in [project].modalities")
    record_path = _attempt_file(project)

    def record(**values) -> None:
        if record_path:
            _write_atomic(record_path, json.dumps({"unit": text, "host": socket.gethostname(),
                                                   "ended_at": _now(), **values}, indent=1) + "\n")

    if unit.route == "eeg" and all(item.route == "eeg" and item.subject for item in units):
        return _run_eeg_task(project, units, record, out)
    if len(units) > 1:
        raise ValueError(f"only EEG subject units share one task, not {text!r}")
    rows = discover(project.bids, load_extensions(_repo()))

    with unit_lock(project, unit) as owner:
        if owner:
            out(f"{unit.id} is being processed by live job {owner}; nothing to do")
            record(status="busy", owner=owner)
            return 0
        if unit_complete(project, unit, rows):
            out(f"{unit.id} is already complete")
            record(status="complete")
            return 0
        offsets = _log_offsets(project, unit)
        try:
            if unit.route in VISIT_ROUTES:
                selected = unit_rows(project, unit, rows)
                if not selected:
                    raise ValueError(f"{unit.id} has no processable visit in the inventory")
                if clean_work:
                    work, _ = work_directory(project, unit.route, selected)
                    for folder in unit_work_folders(work, unit.route, unit.subject, unit.session):
                        if folder.exists():
                            out(f"Dropping work folder {folder} before this retry (file-system error before)")
                            shutil.rmtree(folder, ignore_errors=True)
                output = project.output / unit.route
                output.mkdir(parents=True, exist_ok=True)
                run_stage(project, unit.route, selected, output, organize=False)
                if not unit_complete(project, unit, rows):
                    raise ValueError(f"{unit.id} ended without complete results; see {output / 'qc'}")
            else:
                single = _replace(project, modalities=(unit.route,))
                stages = make_plan(single, rows, _repo())
                if not stages or stages[0].status != "ready":
                    raise ValueError(f"{unit.route} is not ready: {stages[0].reason if stages else 'no stage'}")
                submit(single, stages)
                _write_atomic(state_dir(project) / "done" / f"{unit.route}.json",
                              json.dumps({"signature": unit_signature(project, unit), "at": _now()}) + "\n")
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            scan = log_scan(offsets | {path: 0 for path in _log_offsets(project, unit) if path not in offsets},
                            unit.route)
            record(status="failed", error=str(exc)[:2000], **scan)
            print(f"unifiedneuroprep: {unit.id} failed: {exc}", file=sys.stderr, flush=True)
            if scan["hint"]:
                print(f"last error line in the tool logs: {scan['hint']}", file=sys.stderr, flush=True)
            return 1
    record(status="complete")
    out(f"{unit.id} complete")
    return 0


# ---------------------------------------------------------------- finish job

def decide(state: str, scan: dict, retries_done: int, max_retries: int = MAX_RETRIES,
           signature: "triage.Signature | None" = None) -> str:
    """alive | max_retries | retry | retry_clean | review (data or workflow error: never resubmitted).

    A FAILED task (or one without accounting) whose logs match a catalog signature follows the signature's retry
    class; tasks Slurm stopped itself (time, memory, preemption, node, cancel) and unmatched failures follow the
    older rule below."""
    if state in ALIVE_STATES:
        return "alive"
    if signature is not None and state in ("FAILED", "unknown"):
        if signature.decision == "review":
            return "review"
        return "max_retries" if retries_done >= max_retries else signature.decision
    rerun_fixable = state in FIXABLE_STATES or (state == "FAILED" and (scan.get("memory") or scan.get("time") or
                                                                         scan.get("fixable")))
    infra = state == "FAILED" and scan.get("infra")
    if not (rerun_fixable or infra):
        return "review"
    if retries_done >= max_retries:
        return "max_retries"
    return "retry" if rerun_fixable else "retry_clean"


def retry_size(project: Project, attempt: dict, state: str, scan: dict,
               max_hours: float | None = None) -> tuple[float, str]:
    """(memory GB, time) of a retry, as the lab rule: every retry gets 2 x the time (at most 47 h or
    [slurm].max_time, and at most the partition's limit max_hours) and 1.5 x the memory rounded up to whole GB
    (at most [slurm].max_mem_gb)."""
    mem_gb, time_limit = float(attempt["mem_gb"]), attempt["time"]
    cap = hours(project.slurm["max_time"]) if project.slurm.get("max_time") else MAX_RETRY_HOURS
    if max_hours:
        cap = min(cap, max_hours)
    time_limit = format_hours(min(hours(time_limit) * RETRY_TIME_FACTOR, cap))
    mem_gb = math.ceil(mem_gb * RETRY_MEM_FACTOR)
    if project.slurm.get("max_mem_gb"):
        mem_gb = min(mem_gb, float(project.slurm["max_mem_gb"]))
    return mem_gb, time_limit


def finish(project: Project, config: Path, out=print) -> int:
    """Classify ended tasks, resubmit what a rerun fixes (bounded), and finish the project when nothing is left."""
    from .extensions import load_extensions
    rows = discover(project.bids, load_extensions(_repo()))
    max_retries = int(project.slurm.get("max_retries", MAX_RETRIES))
    max_hours = partition_max_hours(project)
    with locked_state(project) as state:
        alive = alive_jobs()
        open_units = [(uid, record) for uid, record in state["units"].items()
                      if record.get("attempts") and record["attempts"][-1].get("decision") is None
                      and not attempt_state(alive, record["attempts"][-1])]
        accounting = sacct_states([record["attempts"][-1]["array"] for _, record in open_units])
        retries: dict[tuple, list[tuple[Unit, bool]]] = {}
        seen: Counter = Counter()  # processing log: what this finish job decided
        retry_why: Counter = Counter()
        left_why: Counter = Counter()
        for uid, record in open_units:
            unit = Unit.parse(uid)
            attempt = record["attempts"][-1]
            slurm_state = accounting.get(f"{attempt['array']}_{attempt['task']}", "unknown")
            outcome = _json(state_dir(project) / "attempts" / f"{attempt['array']}_{attempt['task']}.json")
            per_unit = outcome.get("units")  # a task of several units (EEG) records each one
            if isinstance(per_unit, dict) and isinstance(per_unit.get(uid), dict):
                outcome = {**outcome, **per_unit[uid]}
            attempt["slurm_state"] = slurm_state
            if unit_complete(project, unit, rows):
                attempt["decision"] = "complete"
                record.update(status="complete", reason="", evidence="")
                seen["complete"] += 1
                continue
            if outcome.get("status") == "busy":
                attempt["decision"] = "busy"  # another live job owned the unit; its own record decides
                continue
            scan = log_scan({attempt.get("log", ""): 0}, unit.route)
            for key in ("memory", "time", "fixable", "infra"):
                scan[key] = bool(scan[key] or outcome.get(key))
            hint = outcome.get("error") or outcome.get("hint") or scan["hint"] or "no error line in the logs"
            if slurm_state == "COMPLETED":
                slurm_state = "FAILED"  # exit 0 without complete results is judged like a failure
            signature = triage.choose(slurm_state, unit.route, [scan.get("failure"), outcome.get("failure")],
                                      str(outcome.get("error", "")))
            decision = decide(slurm_state, scan, int(record.get("retries", 0)), max_retries, signature)
            attempt["decision"] = decision
            attempt["failure"] = record["failure"] = signature.id if signature else None
            # The signature name is added unless the Slurm state already says it (TIMEOUT, OUT_OF_MEMORY, ...).
            tag = f" [{signature.id}]" if signature and slurm_state not in signature.slurm_states else ""
            if decision in ("retry", "retry_clean"):
                mem_gb, time_limit = retry_size(project, attempt, slurm_state, scan, max_hours)
                attempt.update(next_mem_gb=mem_gb, next_time=time_limit)
                record["retries"] = int(record.get("retries", 0)) + 1
                record.update(status="retrying", reason=f"{slurm_state}{tag}: {hint}"[:500],
                              evidence=attempt.get("log", ""))
                retries.setdefault((unit.route, attempt["cpus"], mem_gb, time_limit), []).append(
                    (unit, decision == "retry_clean"))
                seen["retry"] += 1
                retry_why[f"{unit.route} {slurm_state}{tag}" + (" (work folder dropped)"
                                                                if decision == "retry_clean" else "")] += 1
                continue
            if decision == "max_retries":
                reason = f"still failing after {record.get('retries', 0)} automatic retries ({slurm_state}{tag}): {hint}"
            elif signature is not None:
                kind = ("data problem" if signature.retry == "do-not-retry-data-problem"
                        else "needs a setting change or a person's decision")
                reason = (f"{slurm_state} ({signature.id}: {kind}, not retried automatically): {signature.cause} "
                          f"Fix: {signature.fix} Last error: {hint}")
            else:
                reason = f"{slurm_state} (data or workflow error, not retried automatically): {hint}"
            record.update(status="left_out", reason=reason[:1000], evidence=attempt.get("log", ""),
                          signature=unit_signature(project, unit))
            seen["left_out"] += 1
            left_why[f"{unit.route}: {reason[:160]}"] += 1
        new_arrays, refused, retry_note = [], 0, ""
        if retries:
            round_number = int(state.get("round", 0)) + 1
            for (route, cpus, mem_gb, time_limit), items in retries.items():
                accepted, not_sent, error = _submit_arrays(project, config, state, route,
                                                           _task_groups(project, route, items, max_hours), cpus,
                                                           mem_gb, time_limit, round_number)
                new_arrays += accepted
                if not_sent:
                    refusal = triage.classify(error)
                    for unit, _ in not_sent:
                        state["units"][unit.id].update(status="left_out", reason=f"retry not submitted: {error}"[:1000],
                                                       signature=unit_signature(project, unit),
                                                       failure=refusal.id if refusal else None)
            if new_arrays:
                state["round"] = round_number
                job = _submit_finish(project, config, state, new_arrays, round_number, max_hours)
                out(f"Retry round {round_number}: arrays {', '.join(new_arrays)}; finish job {job}")
                retry_note = f"retry round {round_number}: arrays {', '.join(new_arrays)}; next finish job {job}"
            refused = sum(1 for items in retries.values() for unit, _ in items
                          if state["units"][unit.id].get("status") == "left_out")
        still = _project_alive(state, alive, arrays_only=True)
        final = not new_arrays and not still
        details = [f"{len(open_units)} ended task(s) classified: {seen['complete']} complete, "
                   f"{seen['retry']} to retry, {seen['left_out']} left out"]
        if new_arrays:
            details.append(retry_note)
        details += [f"retry: {n} x {why}" for why, n in retry_why.most_common(6)]
        if refused:
            details.append(f"left out: {refused} retry unit(s) not submitted (sbatch refused; see ./run.sh status)")
        details += [f"left out: {n} x {why}" for why, n in left_why.most_common(6)]
        if left_why or refused:
            details.append(f"left-out tables: {project.output}/<route>/left_out.tsv; reasons also in ./run.sh status")
        if still:
            details.append(f"still queued or running: {', '.join(still)}")
        log_step(project, "all", "finish", "done", details)
    if final:
        _final_steps(project, out)
    report = status_text(project)
    _write_atomic(status_report_path(project), report)
    out(report)
    return 0


def collect_eeg(project: Project) -> Path:
    """Write the EEG route outputs (index.csv, eeg_settings.json, processing_manifest.json) from the per-subject
    results of the EEG array tasks: pipelines/eeg/generic/preprocess.py --collect, run with this Python (it
    reads JSON files only; the package versions come from the tasks' environment)."""
    from .workflow import eeg_env
    output = project.output / "eeg"
    index = output / "index.csv"
    before = index.stat().st_mtime_ns if index.is_file() else None
    env = {**os.environ, **eeg_env(project, 1, None), "EEG_RUNTIME": "python", "EEG_PYTHON": sys.executable,
           "EEG_COLLECT": "true"}
    env.pop("EEG_PARTICIPANTS", None)
    entry = _repo() / "pipelines/eeg/generic/run_local.sh"
    result = subprocess.run(["bash", str(entry), str(project.bids), str(output), project.name], env=env,
                            capture_output=True, text=True, timeout=3600)
    # Exit code 1 also means "some recording failed"; the rewritten index is the proof that the collection ran.
    if not index.is_file() or index.stat().st_mtime_ns == before:
        raise RuntimeError(f"EEG collection failed (exit {result.returncode}): "
                           + (result.stderr.strip() or result.stdout.strip())[-500:])
    return index


def _collect_steps(project: Project, out, problems: list[str]) -> None:
    from .leftout import write_left_out
    from .organize import organize_route, organize_smri
    from .processing_log import log_qc, log_route_counts
    from .qc import write_qc
    if "eeg" in project.modalities and (project.output / "eeg" / EEG_UNITS).is_dir():
        try:
            out(f"EEG route index -> {collect_eeg(project)}")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            problems.append(f"eeg index: {exc}")
    for route in project.modalities:
        root = project.output / route
        try:
            if route == "smri" and (root / "derivatives").is_dir():
                organize_smri(root)
            elif route in VISIT_ROUTES and (root / "derivatives").is_dir():
                organize_route(root)
            write_left_out(project, route)
        except (OSError, ValueError, RuntimeError) as exc:
            problems.append(f"{route} indexes: {exc}")
    for route in project.modalities:
        log_route_counts(project, route)
    try:
        path, summary = write_qc(project)
        out(f"QC evidence index -> {path}")
        log_qc(project, path, summary)
    except (OSError, ValueError, RuntimeError) as exc:
        problems.append(f"QC collection: {exc}")


def _final_steps(project: Project, out) -> None:
    from .locks import LockTimeout, project_lock
    from .package import package_project
    from .processing_log import log_package
    problems = []
    # Route tables and QC summary: one writer at a time (a second finish job, ./run.sh qc or package may run at the
    # same time; locks.py). The packages take their own lock after this one is released (order: package, collect).
    try:
        with project_lock(project, "collect"):
            _collect_steps(project, out, problems)
    except LockTimeout as exc:  # the other run still writes them: leave the tables and packages to it
        problems.append(f"route tables, QC and packages not written: {exc}")
        for problem in problems:
            print(f"unifiedneuroprep: {problem}", file=sys.stderr)
        log_step(project, "all", "finish", "warning", problems)
        return
    try:
        shareable = bool(load_state(project).get("package_shareable"))
        archives = package_project(project, shareable=shareable)
        for archive in archives:
            out(f"Local package -> {archive}")
        log_package(project, archives, shareable=shareable)
    except (OSError, ValueError, RuntimeError) as exc:
        problems.append(f"packaging: {exc}")
    for problem in problems:
        print(f"unifiedneuroprep: {problem}", file=sys.stderr)
    if problems:
        log_step(project, "all", "finish", "warning", problems)


# ---------------------------------------------------------------- status and cancel

def status_text(project: Project) -> str:
    """Per route: complete / queued / running / retrying / left out (with reasons) / not submitted, and job ids."""
    import csv
    from collections import Counter
    from .extensions import load_extensions
    state = load_state(project)
    try:
        alive = alive_jobs()
        note = ""
    except RuntimeError as exc:
        alive, note = {}, f"(queue unavailable: {exc})"
    try:
        rows = discover(project.bids, load_extensions(_repo()))
    except OSError:
        rows = []
    lines = [f"UnifiedNeuroPrep status for {project.name} ({project.output}) {note}".rstrip(),
             f"{'route':8}{'complete':>9}{'queued':>8}{'running':>8}{'retrying':>9}{'left_out':>9}{'pending':>8}"]
    reasons: list[str] = []
    not_submitted: Counter = Counter()
    for route in project.modalities:
        units = ([Unit(route)] if route not in (*VISIT_ROUTES, "eeg") else
                 [Unit(route, s) for s in dict.fromkeys(r.participant_id for r in eligible_rows(project, route, rows))]
                 if route in ("dwi", "eeg") else
                 [Unit(route, r.participant_id, r.session_id) for r in eligible_rows(project, route, rows)])
        count = Counter()
        why = Counter()
        planned_out = {}
        table = project.output / route / "left_out.tsv"
        if table.is_file():
            with table.open(newline="", encoding="utf-8") as stream:
                for item in csv.DictReader(stream, delimiter="\t"):
                    if item.get("category") not in ("not_processed", ""):
                        planned_out[(item["participant_id"], item["session_id"])] = item.get("reason", "")
        for unit in units:
            record = state["units"].get(unit.id, {})
            attempts = record.get("attempts", [])
            queue = attempt_state(alive, attempts[-1]) if attempts else None
            if queue:
                kind = "retrying" if record.get("retries") else ("queued" if queue == "PENDING" else "running")
            elif unit_complete(project, unit, rows):
                kind = "complete"
            elif record.get("status") == "left_out":
                kind = "left_out"
                why[record.get("reason", "")[:160]] += 1
            elif (unit.subject, unit.session) in planned_out:
                kind = "left_out"
                why[planned_out[(unit.subject, unit.session)][:160]] += 1
            elif record.get("status") == "retrying":
                kind = "retrying"
            else:
                kind = "pending"
                if record.get("status") == "not_submitted":
                    not_submitted[route] += 1
            count[kind] += 1
        planned_extra = [reason for key, reason in planned_out.items()
                         if not any((u.subject, u.session) == key for u in units)]
        count["left_out"] += len(planned_extra)
        why.update(reason[:160] for reason in planned_extra)
        lines.append(f"{route:8}{count['complete']:>9}{count['queued']:>8}{count['running']:>8}"
                     f"{count['retrying']:>9}{count['left_out']:>9}{count['pending']:>8}")
        reasons += [f"  {route}: {n} x {reason}" for reason, n in why.most_common(10)]
    jobs = _project_alive(state, alive)
    lines.append("Queued or running jobs: " + (", ".join(
        f"{job} ({_job_kind(state, job)})" for job in jobs) if jobs else "none"))
    if reasons:
        lines.append("Left out (reasons):")
        lines += reasons
    if not_submitted:
        lines.append("Not submitted (sbatch refused them, e.g. a submit limit): " + ", ".join(
            f"{route} {n}" for route, n in not_submitted.items()) + "; counted as pending. Run ./run.sh run again "
            "when there is room; it submits only these.")
    try:
        lines += triage.status_lines(triage.collect_failures(project, rows, state, alive))
    except (OSError, ValueError) as exc:
        lines.append(f"Failure causes not available: {exc}")
    if not jobs and any(record.get("status") in ("submitted", "retrying") and record.get("attempts") and
                        record["attempts"][-1].get("decision") is None for record in state["units"].values()):
        lines.append("Some tasks ended without a finish job; run ./run.sh run again to classify and resubmit them.")
    return "\n".join(lines) + "\n"


def _job_kind(state: dict, job: str) -> str:
    for item in state.get("arrays", []):
        if item["job"] == job:
            return f"{item['route']} array, round {item['round']}"
    return "finish"


def cancel(project: Project, out=print) -> list[str]:
    """Cancel this project's queued and running jobs (arrays and finish jobs) with one scancel."""
    with locked_state(project) as state:
        alive = alive_jobs()
        jobs = _project_alive(state, alive)
        if not jobs:
            out("No queued or running jobs of this project.")
            return []
        result = _command(["scancel", *jobs])
        if result.returncode:
            raise RuntimeError(f"scancel failed: {result.stderr.strip()}")
        for record in state["units"].values():
            attempts = record.get("attempts", [])
            if attempts and attempts[-1].get("decision") is None and str(attempts[-1].get("array")) in jobs:
                attempts[-1]["decision"] = "cancelled"
                record.update(status="cancelled", reason="cancelled by ./run.sh cancel")
        out("Cancelled: " + ", ".join(jobs))
        log_step(project, "all", "slurm", "stopped", [f"cancelled by ./run.sh cancel: jobs {', '.join(jobs)}",
                                                      "cancelled units are submitted again by the next ./run.sh run"])
        return jobs

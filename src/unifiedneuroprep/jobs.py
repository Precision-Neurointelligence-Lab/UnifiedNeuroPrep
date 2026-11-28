"""One bounded, resumable-to-view local processing job per project output."""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import secrets
import threading
from typing import Callable

from .project import Project


_lock = threading.Lock()
_active: dict[Path, tuple[str, object]] = {}
_instance = secrets.token_hex(12)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _file(project: Project) -> Path:
    return project.output / ".unifiedneuroprep" / "active_job.json"


def _lock_available(path: Path, create: bool = True) -> bool:
    lock_path = path.with_suffix(".lock")
    if not create and not lock_path.is_file():
        return True  # no lock file: no live job holds it
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(stream, fcntl.LOCK_UN)
    return True


def _write(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.part")
    temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _read(path: Path) -> dict | None:
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("invalid local job state")
    return data


def _logs(project: Project, state: dict) -> list[dict]:
    logs = []
    started = datetime.fromisoformat(state["started_at"]).timestamp()
    for modality in state.get("attempted", []):
        folder = project.output / modality / "logs"
        candidates = []
        for path in folder.glob("*.log"):
            try:
                if path.is_file() and path.stat().st_mtime >= started - 5:
                    candidates.append(path)
            except OSError:
                continue
        if not candidates:
            continue
        try:
            latest = max(candidates, key=lambda path: path.stat().st_mtime)
            with latest.open("rb") as stream:
                stream.seek(max(0, latest.stat().st_size - 4096))
                tail = stream.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        logs.append({"modality": modality, "path": str(latest), "tail": tail})
    return logs


def job_status(project: Project, update: bool = True) -> dict:
    """The recorded local job. A job whose workbench process stopped is reported as interrupted; update=False
    (read-only callers) reports it without rewriting the job file."""
    path = _file(project)
    with _lock:
        state = _read(path)
        if state is None:
            return {"status": "none"}
        own = _active.get(path)
        if state.get("status") == "running" and not (
                own and own[0] == state.get("id")) and _lock_available(path, create=update):
            state.update(status="interrupted", phase="stopped", updated_at=_now(),
                         error="The local workbench stopped before this job finished. Inspect outputs and logs before starting another run.")
            if update:
                _write(path, state)
        result = {key: value for key, value in state.items() if key != "instance"}
    result["logs"] = _logs(project, result)
    return result


def start_job(project: Project, attempted: list[str], run: Callable[[Callable], dict]) -> dict:
    """Start work in the attended local web process; closing the browser does not stop it."""
    if not attempted:
        raise ValueError("no ready stages; inspect the plan")
    path = _file(project)
    with _lock:
        existing = _read(path)
        if existing and existing.get("status") == "running" and path in _active:
            raise ValueError("a processing job is already running for this project")
        lock_path = path.with_suffix(".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_stream = lock_path.open("a+b")
        try:
            fcntl.flock(lock_stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            lock_stream.close()
            raise ValueError("a processing job is already running for this project") from exc
        state = {"id": secrets.token_urlsafe(12), "instance": _instance, "status": "running",
                 "phase": "preparing", "attempted": attempted, "stages": {}, "started_at": _now(),
                 "updated_at": _now(), "error": "", "result": None}
        try:
            _active[path] = (state["id"], lock_stream)
            _write(path, state)
        except Exception:
            _active.pop(path, None)
            fcntl.flock(lock_stream, fcntl.LOCK_UN)
            lock_stream.close()
            raise

    def update(phase: str, modality: str = "", status: str = "", detail: str = "") -> None:
        with _lock:
            state["phase"] = phase
            state["updated_at"] = _now()
            if modality:
                state["stages"][modality] = {"status": status, "detail": detail}
            _write(path, state)

    def worker() -> None:
        try:
            result = run(update)
            with _lock:
                state.update(status="completed" if not result.get("errors") else "completed_with_errors",
                             phase="done", updated_at=_now(), result=result)
                _write(path, state)
        except Exception as exc:
            with _lock:
                state.update(status="failed", phase="done", updated_at=_now(), error=str(exc))
                _write(path, state)
        finally:
            with _lock:
                _active.pop(path, None)
                fcntl.flock(lock_stream, fcntl.LOCK_UN)
                lock_stream.close()

    try:
        threading.Thread(target=worker, name="unifiedneuroprep-local-job", daemon=True).start()
    except RuntimeError:
        with _lock:
            _active.pop(path, None)
            fcntl.flock(lock_stream, fcntl.LOCK_UN)
            lock_stream.close()
            state.update(status="failed", phase="done", updated_at=_now(),
                         error="Unable to start the local processing worker")
            _write(path, state)
        raise
    return job_status(project)

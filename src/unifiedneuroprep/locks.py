"""One writer at a time for the project-level outputs that several runs can write at once.

The Slurm finish job, a second finish job (a later submission of the same project), a local ``./run.sh qc`` or
``./run.sh package`` and the web interface can all rebuild the same route tables (products.csv, left_out.tsv), the
QC summary and the packages. Two writers with one fixed temporary name write into the same file: a table can get
rows twice or lose some, and the second rename fails because the first already moved the file. So:

- ``project_lock(project, name)``: an exclusive file lock ``<output>/.unifiedneuroprep/<name>.lock`` held around
  one group step ("collect": route tables + QC summary; "package": the packages). A second run waits (up to
  WAIT_SECONDS, then LockTimeout, a RuntimeError) and then rebuilds from what is on disk. Re-entrant within one
  thread, so a step that calls another (package -> QC summary) does not wait for itself. Lock order: package
  before collect.
- ``temporary_path(path)``: a temporary name of its own per writer, for the write-then-rename of one file.

Platforms without fcntl, or file systems that refuse locks, run without the lock (with unique temporary names).
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
import secrets
import sys
import threading
import time

try:
    import fcntl
except ImportError:  # pragma: no cover - platforms without fcntl write without the lock
    fcntl = None

WAIT_SECONDS = 3 * 3600  # how long a second run waits for the first one
POLL_SECONDS = 2.0
_held = threading.local()


class LockTimeout(RuntimeError):
    """Another run held the lock for longer than the wait."""


def lock_path(project, name: str) -> Path | None:
    output = getattr(project, "output", None)
    return Path(output) / ".unifiedneuroprep" / f"{name}.lock" if output is not None else None


def temporary_path(path: Path) -> Path:
    """A hidden temporary name beside path that no other writer uses."""
    return path.with_name(f".{path.name}.{os.getpid()}-{secrets.token_hex(4)}.part")


@contextlib.contextmanager
def project_lock(project, name: str, wait: float | None = None):
    """Hold the project's exclusive lock `name` (see the module text); yields the lock path or None (no lock)."""
    path = lock_path(project, name)
    held = getattr(_held, "paths", None)
    if held is None:
        held = _held.paths = set()
    if fcntl is None or path is None:
        yield None
        return
    key = os.path.abspath(path)
    if key in held:  # this thread already holds it
        yield path
        return
    wait = WAIT_SECONDS if wait is None else wait
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("a+")
    except OSError as exc:
        print(f"unifiedneuroprep: WARNING {path} not writable ({exc}); continuing without the {name} lock",
              file=sys.stderr)
        yield None
        return
    with stream:
        deadline, told, locked = time.monotonic() + wait, False, True
        while True:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise LockTimeout(f"another run still holds {path} after {wait:.0f} s; run this step again "
                                       "when it has ended") from None
                if not told:
                    print(f"unifiedneuroprep: another run is writing the {name} outputs of {project.output}: "
                          f"waiting (up to {wait:.0f} s)", file=sys.stderr, flush=True)
                    told = True
                time.sleep(min(POLL_SECONDS, left))
            except OSError as exc:  # a file system without locks
                print(f"unifiedneuroprep: WARNING no file lock on {path} ({exc}); continuing without it",
                      file=sys.stderr)
                locked = False
                break
        held.add(key)
        try:
            yield path
        finally:
            held.discard(key)
            if locked:
                fcntl.flock(stream, fcntl.LOCK_UN)

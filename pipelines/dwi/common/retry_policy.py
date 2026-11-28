#!/usr/bin/env python3
"""Which failed array tasks a plain rerun fixes: the retry rule shared by every lab pipeline (fMRI, DWI, later ones).

Rule 5 of common/README.md (user 2026-11-10): a task that failed for a reason a resume fixes is resubmitted with the
NEXT submission round of its dataset, as its own array and NOT counted in the round's batch size (only the free
job-cap room limits new + retries together, retries first), at most MAX_ROUNDS times per task; file system incidents
too, after their work directory is dropped. Data and workflow errors are never resubmitted automatically: they are
reported for a person in the same round.

Resume fixes (decision "retry"): Slurm state TIMEOUT, PREEMPTED, NODE_FAIL, OUT_OF_MEMORY, BOOT_FAIL, DEADLINE,
CANCELLED, no Slurm record ("unknown"), or FAILED with a log line about memory, the time limit, preemption, a node
failure, or a FreeSurfer stats file damaged by a kill ("damaged stats file", tools/fs_status.py).
Infrastructure (decision "retry_clean", user 2026-11-10: rerun automatically in the next round, do not wait for the
last one): FAILED with Input/output error, disk I/O error (SQLite), Errno 5 / 108, transport endpoint shutdown, stale file handle. A half-written
work cache can make the resume fail again at the same step (ExampleStudy 2026-11-02/03), so the pipeline drops the task's
work directory (not its finished outputs, e.g. FreeSurfer) before it resubmits. The incident is still reported to the
person (support draft: nodes, times, job ids).
Everything else is "review" (data or workflow error, e.g. a FreeSurfer error; no space / quota): never resubmitted
automatically, but its pictures and logs go to the review packet of the same round (common/failure_review.py).

Python 3.6 compatible, standard library only (runs on login nodes, in jobs and in containers).
    import retry_policy as rp
    states = rp.last_states(["123", "456"])            # {"123_4": "TIMEOUT", ...}
    hint, fixable_log, infra_log = rp.log_scan(["x.out", "x.err"])
    decision = rp.decide(states.get("123_4", "unknown"), fixable_log, rounds_done, max_rounds, infra_log)
    # alive | max_rounds | retry | retry_clean | review
    rp.retry_resources("16:00:00", "24G")              # ("32:00:00", "36G"): the one retry size of every pipeline

Retry resources (user 2026-11-14, one rule in every pipeline): a retry asks for twice the time (at most 47 h) and 1.5
times the memory of the first submission, so a task that ran out of either does not fail the same way again.
  python3 common/retry_policy.py resources <time> <mem>   # prints "<time> <mem>" for shell scripts
"""
import os
import re
import subprocess

FIXABLE_STATES = {"TIMEOUT", "PREEMPTED", "NODE_FAIL", "OUT_OF_MEMORY", "BOOT_FAIL", "DEADLINE", "CANCELLED",
                  "unknown"}
ALIVE_STATES = {"PENDING", "RUNNING", "REQUEUED", "CONFIGURING", "COMPLETING", "RESIZING", "SUSPENDED"}
FIXABLE_LOG = re.compile(r"(out of memory|oom[- _]?kill|\bkilled\b|memoryerror|cannot allocate memory|"
                         r"brokenprocesspool|resource temporarily unavailable|due to time limit|preempt|node fail|"
                         # a FreeSurfer stats file cut short by a kill (tools/fs_status.py, 2026-11-14): the rerun
                         # removes it at task start and recon-all writes it again
                         r"damaged stats file)", re.I)
# "disk i/o error": SQLite on $SCRATCH (pybids layout database at fMRIPrep start), 2026-11-22 example study (fMRI lesson 82)
INFRA_LOG = re.compile(r"(input/output error|disk i/o error|errno 5\b|\[errno 5\]|errno 108|transport endpoint|"
                       r"stale file handle)", re.I)
ERR = re.compile(r"(error|exception|traceback|killed|oom|out of memory|due to time limit|cancelled|no space|"
                 r"preempt|requeue)", re.I)
MAX_ROUNDS = 3


def last_states(jobs):
    """{"<job>_<task>": state} for the given array jobs (sacct, last attempt of each task)."""
    st = {}
    for job in sorted(set(j for j in jobs if j)):
        try:
            out = subprocess.run(["sacct", "-j", job, "-X", "-n", "-P", "-o", "JobID,State"], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, universal_newlines=True, timeout=120).stdout
        except Exception:
            continue
        for line in out.splitlines():
            f = line.split("|")
            if len(f) >= 2 and "_" in f[0] and "[" not in f[0]:
                st[f[0]] = f[1].split()[0]
    return st


def log_scan(paths):
    """(last error-like line, rerun-fixable cause seen, infrastructure (file system) error seen) over the log files."""
    hint, fixable, infra, seen = "", False, False, False
    for p in paths:
        if not p or not os.path.isfile(p):
            continue
        seen = True
        try:
            with open(p, errors="replace") as fh:
                for line in fh:
                    if ERR.search(line):
                        hint = line.strip()
                    if FIXABLE_LOG.search(line):
                        fixable = True
                    if INFRA_LOG.search(line):
                        infra = True
        except OSError:
            return "log unreadable", False, False
    if not seen:
        return "no log", False, False
    return (hint or "no error line in log")[:300].replace("\t", " "), fixable, infra


def log_hint(paths):
    """(last error-like line, True when any line points at a cause a rerun can fix)."""
    h, f, _ = log_scan(paths)
    return h, f


def decide(state, log_fixable, rounds_done, max_rounds=MAX_ROUNDS, log_infra=False):
    """alive (still queued or running: decide later) | max_rounds | retry | retry_clean (infrastructure) | review."""
    if state in ALIVE_STATES:
        return "alive"
    if rounds_done >= max_rounds:
        return "max_rounds"
    if state in FIXABLE_STATES or (state == "FAILED" and log_fixable):
        return "retry"
    if state == "FAILED" and log_infra:
        return "retry_clean"
    return "review"


MAX_RETRY_HOURS = 47


def _hours(t):
    """Slurm time ([D-]HH:MM[:SS] or minutes) -> hours."""
    t = str(t).strip()
    days = 0
    if "-" in t:
        d, t = t.split("-", 1)
        days = int(d)
    f = [int(x) for x in t.split(":")]
    if len(f) == 1:
        return days * 24 + f[0] / 60.0
    while len(f) < 3:
        f.append(0)
    return days * 24 + f[0] + f[1] / 60.0 + f[2] / 3600.0


def _mem_mb(m):
    m = str(m).strip().upper().rstrip("B")
    unit = {"K": 1 / 1024.0, "M": 1, "G": 1024, "T": 1024 * 1024}
    return float(m[:-1]) * unit[m[-1]] if m[-1] in unit else float(m)


def retry_resources(time_limit, mem, time_factor=2.0, mem_factor=1.5, max_hours=MAX_RETRY_HOURS):
    """(time, mem) of a retry: time x2 (at most max_hours), memory x1.5 rounded up to whole GB."""
    h = min(_hours(time_limit) * time_factor, max_hours)
    mins = int(round(h * 60))
    gb = int(-(-_mem_mb(mem) * mem_factor // 1024))
    return "%02d:%02d:00" % (mins // 60, mins % 60), "%dG" % gb


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 4 and sys.argv[1] == "resources":
        print(*retry_resources(sys.argv[2], sys.argv[3]))
    else:
        sys.exit("usage: retry_policy.py resources <time> <mem>")

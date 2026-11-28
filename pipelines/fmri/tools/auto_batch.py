#!/usr/bin/env python3
"""Choose the next fMRIPrep batch for run_all.sh AUTO_BATCH=<n> (called by tools/auto_batch_submit.sh).

Order: every session that was never submitted, in batches of n. With --retry-out (default of auto_batch_submit.sh since
2026-11-10, user request) the failures of the earlier batches that a rerun can fix go with the NEXT batch, on top of
the n new sessions (not counted in n; only --room, the free job-cap room, limits both together; retries first).
Without --retry-out: retry rounds only after every session was submitted. A retry (at most --max-rounds per
session, default 3) is for a session that was submitted, still has no done marker AND failed for a reason a rerun can fix:
Slurm state TIMEOUT, PREEMPTED, NODE_FAIL, OUT_OF_MEMORY, BOOT_FAIL, DEADLINE, CANCELLED, or FAILED with a log line about
memory, the time limit or preemption, or no Slurm record at all (Reruns table row 1 in docs/LESSONS.md), or
FAILED with a file system / infrastructure line (Input/output error, disk I/O error, Errno 5 / 108, transport endpoint,
stale file handle; Reruns row 11): decision "retry_clean", the work directory is dropped first. THE RULES ARE IN
common/retry_policy.py (decide, FIXABLE_LOG, INFRA_LOG): read that file, not this summary, when you need the exact set.
Every other failure (data or workflow error: rows 4-10, unknown crashes) is NOT resubmitted: it is listed with
decision "review" for a person.
An array task that only logged "<tag> is being processed by task <id>; this task ... exits without running" (the
session lock was held by a bigmem pack job or another task) is classified by that lock holder instead (2026-11-19,
ExampleStudy): its Slurm state / the slot's exit code in fmriprep_pack_<id>.out and its per-session log
fmriprep_pack_<id>_<tag>.out, with the same rule; a holder still running the session is decided later.

  auto_batch.py next   --candidates <list> --jobs <fmriprep_jobs.txt> --state <state.tsv> --limit <n> --out <list>
                       [--retry-out <list> --room <k>] [--report <tsv> --logdir <dir> --max-rounds <k>]
      candidates: "<sub> <ses> <n_bold>" lines from make_fmriprep_sessions.sh (T1w present, no done marker, not in
      exclude_sessions.txt). Prints "kind=new|retry|none n=<k> n_retry=<r> review=<m> causes=<state:count,...>" and
      writes the chosen lines to --out (with --retry-out: new sessions to --out, retries to --retry-out). Before a retry batch the report gets one row per failed session: last array task, Slurm state,
      last error-like line of its log and the decision (retry / review / max_rounds).
  auto_batch.py record --state <state.tsv> --kind new|retry --list <list> --jobs <id:id>
      appends the submitted batch to the state file (retry counts are taken from the rows with kind retry).
"""
import argparse
import os
import re
import subprocess
import sys
import time


def read_pairs(path):
    out = []
    if path and os.path.isfile(path):
        for line in open(path):
            f = line.split()
            if len(f) >= 2 and not f[0].startswith("#"):
                out.append((f[0], f[1], line.rstrip("\n")))
    return out


def submitted(jobs_file):
    """(sub, ses) -> list of (array job id, task index) in submission order, from fmriprep_jobs.txt part files."""
    seen = {}
    if not os.path.isfile(jobs_file):
        return seen
    for line in open(jobs_file):
        f = line.split()
        if len(f) < 2:
            continue
        job, part = f[0], f[1]
        for i, (sub, ses, _) in enumerate(read_pairs(part), start=1):
            seen.setdefault((sub, ses), []).append((job, i))
    return seen


def retried(state_file):
    """(sub, ses) -> number of retry batches of this run that contained the session."""
    n = {}
    if os.path.isfile(state_file):
        for line in open(state_file):
            f = line.rstrip("\n").split("\t")
            if len(f) >= 4 and f[1] == "retry":
                for s, t, _ in read_pairs(f[2]):
                    n[(s, t)] = n.get((s, t), 0) + 1
    return n


# The retry rule (which failures a rerun fixes, states, log patterns, max rounds) is shared by every lab pipeline:
# common/retry_policy.py (rule 5 of common/README.md).
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "common"))
import retry_policy as rp  # noqa: E402

last_states = rp.last_states


def log_hint(logdir, job, task):
    """(last error-like line, rerun-fixable cause seen, infrastructure error seen)."""
    return rp.log_scan([os.path.join(logdir or "", f"fmriprep_{job}_{task}.out")])


# Session lock (2026-11-19, ExampleStudy): a task whose session is locked by another live job (a slot of a bigmem pack,
# 01_fmriprep/fmriprep_pack.sbatch, or a duplicate array task) only writes this line and exits 0 (COMPLETED, "no error
# line in log"). Its Slurm state and log say nothing about the session: the lock holder's state and log decide.
LOCK_LINE = re.compile(r"(\S+) is being processed by task (\S+); this task \((\S+)\) exits without running")
PACK_EXIT = re.compile(r"pack (\S+): slot \d+: (\S+) exit (\d+)\s*$")
LOCK_HEAD_BYTES = 65536     # the lock line is written before any work: the head of the log is enough


def lock_holder(path):
    """(tag, holder id) when the log at path ends a task that left its session to another job, else None."""
    try:
        with open(path, errors="replace") as fh:
            head = fh.read(LOCK_HEAD_BYTES)
    except OSError:
        return None
    m = None
    for m in LOCK_LINE.finditer(head):
        pass
    return (m.group(1), m.group(2)) if m else None


_plain_states = {}


def plain_job_state(job):
    """Slurm state of a plain (non-array) job such as a pack job (sacct, last record); "unknown" without a record."""
    if job not in _plain_states:
        st = "unknown"
        try:
            out = subprocess.run(["sacct", "-j", job, "-X", "-n", "-P", "-o", "JobID,State"], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, universal_newlines=True, timeout=120).stdout
            for line in out.splitlines():
                f = line.split("|")
                if len(f) >= 2 and f[0] == job and f[1].strip():
                    st = f[1].split()[0]
        except Exception:
            pass
        _plain_states[job] = st
    return _plain_states[job]


def pack_session_exit(logdir, job, tag):
    """Exit code of the session in the pack's own log (fmriprep_pack_<job>.out, "slot k: <tag> exit <rc>"), or None."""
    rc = None
    try:
        with open(os.path.join(logdir or "", f"fmriprep_pack_{job}.out"), errors="replace") as fh:
            for line in fh:
                m = PACK_EXIT.search(line)
                if m and m.group(1) == job and m.group(2) == tag:
                    rc = int(m.group(3))
    except OSError:
        pass
    return rc


def holder_outcome(logdir, holder, tag, depth=0, seen=()):
    """(state, hint, fixable, infra) of the session as the lock holder ran it; state "alive" = still running there.
    holder "<array>_<task>": that array task (its Slurm state and log fmriprep_<array>_<task>.out). A plain job id: a
    pack job; its session state is FAILED / COMPLETED from the slot's exit code in fmriprep_pack_<id>.out, or the pack's
    own Slurm state when the slot never ended (pack killed at its time limit, preempted, node failure: e.g. TIMEOUT), and
    its log is the per-session log fmriprep_pack_<id>_<tag>.out. A holder that itself left the session to another job is
    followed (at most 3 steps)."""
    if "_" in holder:
        j, _, i = holder.partition("_")
        st = last_states([j]).get(holder, "unknown")
        log = os.path.join(logdir or "", f"fmriprep_{holder}.out")
    else:
        log = os.path.join(logdir or "", f"fmriprep_pack_{holder}_{tag}.out")
        rc = pack_session_exit(logdir, holder, tag)
        if rc is not None:
            st = "COMPLETED" if rc == 0 else "FAILED"
        else:
            st = plain_job_state(holder)
            if st == "COMPLETED":          # pack ended normally but has no exit line for this session: no evidence
                st = "unknown" if not os.path.isfile(log) else st
    if st in rp.ALIVE_STATES:
        return "alive", "", False, False
    nxt = lock_holder(log)
    if nxt and depth < 2 and nxt[1] not in seen and nxt[1] != holder:
        return holder_outcome(logdir, nxt[1], nxt[0], depth + 1, tuple(seen) + (holder,))
    hint, fixable, infra = rp.log_scan([log])
    hint = (f"lock holder {holder} ({os.path.basename(log)}): {hint}")[:300].replace("\t", " ")
    return st, hint, fixable, infra


def retry_candidates(a, cand, sub_map):
    """Sessions submitted earlier, ended without a done marker: (retry lines, report rows)."""
    nret = retried(a.state)
    failed = [c for c in cand if (c[0], c[1]) in sub_map]
    last = {(s, t): sub_map[(s, t)][-1] for s, t, _ in failed}
    states = last_states([j for j, _ in last.values()])
    ok, rows = [], []
    for s, t, line in failed:
        j, i = last[(s, t)]
        tid = f"{j}_{i}"
        st = states.get(tid, "unknown")
        if st in rp.ALIVE_STATES:   # still queued or running (EXTRA_JOBS): decided after it has ended
            continue
        lk = lock_holder(os.path.join(a.logdir or "", f"fmriprep_{j}_{i}.out"))
        if lk and lk[1] != tid:
            # the task left the session to the lock holder: classify by the holder (last_task stays the array task)
            st, hint, log_fixable, log_infra = holder_outcome(a.logdir, lk[1], lk[0] or f"sub-{s}_ses-{t}")
            if st == "alive":       # the holder still runs this session: decided after it has ended
                continue
        else:
            hint, log_fixable, log_infra = log_hint(a.logdir, j, i)
        dec = rp.decide(st, log_fixable, nret.get((s, t), 0), a.max_rounds, log_infra)
        rows.append((s, t, tid, st, hint, dec))
        if dec in ("retry", "retry_clean"):
            ok.append((s, t, line))
    return ok, rows


def cmd_next(a):
    cand = read_pairs(a.candidates)
    sub_map = submitted(a.jobs)
    new = [c for c in cand if (c[0], c[1]) not in sub_map]
    kind, pick, retry_pick, rows = "none", [], [], []
    if a.retry_out:
        # retries ride along with every batch, outside the batch size; the cap room limits both (retries first)
        room = a.room if a.room is not None else a.limit
        ok, rows = retry_candidates(a, cand, sub_map)
        retry_pick = ok[: max(room, 0)]
        pick = new[: max(min(a.limit, room - len(retry_pick)), 0)]
        kind = "new" if pick else ("retry" if retry_pick else "none")
        chosen = {(s, t) for s, t, _ in retry_pick}
        rows = [r for r in rows if r[5] not in ("retry", "retry_clean") or (r[0], r[1]) in chosen]
    elif new:
        kind, pick = "new", new[: a.limit]
    else:
        ok, rows = retry_candidates(a, cand, sub_map)
        if ok:
            kind, pick = "retry", ok[: a.limit]
        chosen = {(s, t) for s, t, _ in pick}
        # one report block per decision point; sessions not chosen because of the batch size come back next time
        rows = [r for r in rows if r[5] not in ("retry", "retry_clean") or (r[0], r[1]) in chosen]
    with open(a.out, "w") as fh:
        for _, _, line in pick:
            fh.write(line + "\n")
    if a.retry_out:
        with open(a.retry_out, "w") as fh:
            for _, _, line in retry_pick:
                fh.write(line + "\n")
    if a.clean_out:     # infrastructure failures among the chosen retries: their work directory is dropped first
        chosen = {(s, t) for s, t, _ in (retry_pick if a.retry_out else pick)}
        with open(a.clean_out, "w") as fh:
            for r in rows:
                if r[5] == "retry_clean" and (r[0], r[1]) in chosen:
                    fh.write(f"{r[0]} {r[1]}\n")
    if rows and a.report:
        new_file = not os.path.isfile(a.report)
        with open(a.report, "a") as fh:
            if new_file:
                fh.write("time\tsub\tses\tlast_task\tlast_state\tdecision\tlog_hint\n")
            now = time.strftime("%F %T")
            for s, t, tid, st, hint, dec in rows:
                fh.write(f"{now}\t{s}\t{t}\t{tid}\t{st}\t{dec}\t{hint}\n")
    causes = {}
    for r in rows:
        if r[5] in ("retry", "retry_clean"):
            k = r[3] + ("+infra" if r[5] == "retry_clean" else "")
            causes[k] = causes.get(k, 0) + 1
    n_review = sum(r[5] not in ("retry", "retry_clean") for r in rows)
    n_retry = len(retry_pick) if a.retry_out else (len(pick) if kind == "retry" else 0)
    print(f"kind={kind} n={len(pick)} n_retry={n_retry} review={n_review} causes="
          + (",".join(f"{k}:{v}" for k, v in sorted(causes.items())) or "-"))


def cmd_record(a):
    with open(a.state, "a") as fh:
        fh.write(f"{time.strftime('%F %T')}\t{a.kind}\t{os.path.abspath(a.list)}\t{a.jobs}\n")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)
    n = sp.add_parser("next")
    n.add_argument("--candidates", required=True)
    n.add_argument("--jobs", required=True)
    n.add_argument("--state", required=True)
    n.add_argument("--limit", type=int, required=True)
    n.add_argument("--out", required=True)
    n.add_argument("--report")
    n.add_argument("--logdir")
    n.add_argument("--max-rounds", type=int, default=3)
    n.add_argument("--retry-out", help="write the retries here (they go with this batch, outside --limit)")
    n.add_argument("--clean-out", help="sessions whose work directory must be dropped before the retry (infrastructure)")
    n.add_argument("--room", type=int, help="free job-cap room for new + retries together (default --limit)")
    r = sp.add_parser("record")
    r.add_argument("--state", required=True)
    r.add_argument("--kind", choices=["new", "retry"], required=True)
    r.add_argument("--list", required=True)
    r.add_argument("--jobs", required=True)
    a = p.parse_args()
    if a.cmd == "next":
        if a.limit < 1:
            sys.exit("--limit must be >= 1")
        cmd_next(a)
    else:
        cmd_record(a)


if __name__ == "__main__":
    main()

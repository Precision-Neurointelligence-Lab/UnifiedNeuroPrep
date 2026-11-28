#!/usr/bin/env python3
"""Right-size the Slurm requests of queued array tasks from what finished tasks of the same kind really used.

Smaller, accurate requests (time limit, memory) start sooner on a busy cluster: the scheduler can backfill them into
gaps. Requests are only LOWERED, never raised, and only for PENDING tasks: the update names the pending task ids
explicitly (`scontrol update JobId=<array>_[<ranges>]`), because an update of the bare array id also reaches running
tasks or fails as soon as one task runs. The jobs read their memory budget from SLURM_MEM_PER_NODE at run time
(fMRIPrep --mem_mb, QSIPrep/QSIRecon --mem), so a lowered request lowers the program's budget with it.

  new time = max(MIN_TIME, TIME_FACTOR x longest COMPLETED task), rounded up to 15 min
  new mem  = max(MIN_MEM, MEM_FACTOR x largest MaxRSS + MARGIN), rounded up to 1 GB
Measured on COMPLETED tasks only (exit 0, at least --min-task-min 10 minutes long: shorter tasks skipped their work),
at least --min-done of them (default 5), from the --measure jobs (the array itself and earlier arrays of the same step
and dataset). Fewer -> nothing changes. Each pending task keeps any request that is already at or below the new value.

Task sizes (optional, --sizes <tsv>: "<jobid>_<task>\t<size1>\t<size2>..." per line, e.g. the bytes of a session's
T1w and BOLD inputs): a pending task is lowered only when one measured COMPLETED task is at least as large in every
size column. Sessions larger than anything measured keep their request, so a sample of small sessions never shrinks
the large ones (multi-site data, several T1w per session, very long runs). Without --sizes every task is lowered.

Modes:
  watch  (at submission, login node): if the --measure jobs already have enough COMPLETED tasks, submit the apply job
         now; otherwise submit it with --dependency=afterany on --after tasks of the new array, spread evenly over the
         --first-tasks list (pass all task ids to sample the whole list, not only its first entries).
  apply  (inside that small job): measure, lower the pending requests with scontrol, log a line to --log.
  catchup (called when any pipeline job ends and at every watch): retries the watch/apply attempts that Slurm refused.
Refused attempts (2026-11-09): when the user's queue is at a site-specific QOS submit limit
(which may count preemptible jobs), both sbatch and scontrol update are refused, and the array used to keep its large requests
for good. A refused attempt now writes a record to $RIGHTSIZE_PENDING_DIR (default ~/.rightsize_pending, one per user,
shared by the fMRI and DWI pipelines). catchup runs at most once per RIGHTSIZE_CATCHUP_EVERY seconds (600), does
nothing while the queue is within 5 jobs of RIGHTSIZE_SUBMIT_LIMIT (2000), drops records whose array has no pending
task left, applies at once when enough tasks have COMPLETED, otherwise submits the watcher again on the array's live
tasks. Every outcome is a line in the array's --log. No polling: it only runs when a job ends or an array is submitted.
Usage:
  rightsize_array.py watch --array <jid> --measure <jid,jid,..> --first-tasks <i,j,..> --log <tsv> --logdir <dir>
                           [--after 10] [--partition normal] [--sizes <tsv>] [factors...]
  rightsize_array.py apply --array <jid> --measure <jid,jid,..> --log <tsv> [--sizes <tsv>] [--dry-run] [factors...]
  rightsize_array.py catchup [--force]   (--force: ignore the once-per-600-s spacing)
Factors: --time-factor 2.0 --mem-factor 1.5 --mem-margin-gb 2 --min-time-min 60 --min-mem-gb 4 --min-done 5.
Disable in the pipelines with RIGHTSIZE=0. Python 3.6 compatible (runs with the system python3 on login nodes).
"""
import argparse
import glob
import json
import math
import os
import re
import subprocess
import sys
import time


def sh(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return p.returncode, p.stdout, p.stderr


def to_gb(rss):
    rss = rss.strip()
    if not rss:
        return 0.0
    unit = rss[-1].upper()
    mult = {"K": 1.0 / 2 ** 20, "M": 1.0 / 2 ** 10, "G": 1.0, "T": 2.0 ** 10}
    try:
        return float(rss[:-1]) * mult[unit] if unit in mult else float(rss) / 2 ** 30
    except ValueError:
        return 0.0


def measure(jobs, min_sec=600):
    """COMPLETED tasks of the jobs that ran at least min_sec (shorter ones skipped their work, e.g. a session that
    another job holds): dict task id ("<jid>_<task>" or "<jid>") -> (elapsed_seconds, max_rss_gb)."""
    rc, out, _ = sh(["sacct", "-n", "-P", "-j", ",".join(jobs), "-o", "JobID,State,ElapsedRaw,MaxRSS"])
    state, elapsed, rss = {}, {}, {}
    for line in out.splitlines():
        f = line.split("|")
        if len(f) < 4:
            continue
        jid, st, el, mr = f[0], f[1], f[2], f[3]
        base = jid.split(".")[0]
        if "." not in jid:
            state[base] = st.split()[0] if st else ""
            elapsed[base] = int(el or 0)
        rss[base] = max(rss.get(base, 0.0), to_gb(mr))
    return {k: (elapsed[k], rss.get(k, 0.0)) for k, s in state.items() if s == "COMPLETED" and elapsed[k] >= min_sec}


def minutes(t):
    d, _, hms = t.rpartition("-")
    parts = [int(x) for x in hms.split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    return int(d or 0) * 1440 + parts[0] * 60 + parts[1] + (1 if parts[2] else 0)


def mb(m):
    u = m[-1].upper()
    return int(float(m[:-1]) * {"M": 1, "G": 1024, "T": 1024 ** 2}.get(u, 1)) if u.isalpha() else int(m)


def expand_ids(jid):
    """'123_7' -> ['123_7']; '123_[1-3,5%400]' -> ['123_1', '123_2', '123_3', '123_5']; '123' -> ['123']."""
    m = re.match(r"^(\d+)_\[([^\]]+)\]$", jid)
    if not m:
        return [jid]
    out = []
    for part in m.group(2).split("%")[0].split(","):
        a, _, b = part.partition("-")
        out += ["%s_%d" % (m.group(1), i) for i in range(int(a), int(b or a) + 1)]
    return out


def pending(array):
    """Pending tasks of the array: list of (task id, time limit in minutes, memory in MB)."""
    rc, out, _ = sh(["squeue", "-h", "-r", "-t", "PD", "-j", array, "-o", "%i|%l|%m"])
    rows = []
    for line in out.splitlines():
        f = line.split("|")
        if len(f) != 3:
            continue
        try:
            t, m = minutes(f[1]), mb(f[2])
        except (ValueError, IndexError):
            continue
        rows += [(i, t, m) for i in expand_ids(f[0].strip())]
    return rows


def compress(ids):
    """['123_1', '123_2', '123_3', '123_7'] -> ['123_[1-3,7]'] in chunks of at most 100 ranges per job id."""
    by_job = {}
    for i in ids:
        j, _, t = i.partition("_")
        by_job.setdefault(j, []).append(int(t) if t else None)
    out = []
    for j, tasks in sorted(by_job.items()):
        if None in tasks:
            out.append(j)
            continue
        tasks = sorted(set(tasks))
        ranges, start, prev = [], tasks[0], tasks[0]
        for t in tasks[1:] + [None]:
            if t is not None and t == prev + 1:
                prev = t
                continue
            ranges.append("%d" % start if start == prev else "%d-%d" % (start, prev))
            if t is not None:
                start = prev = t
        for k in range(0, len(ranges), 100):
            out.append("%s_[%s]" % (j, ",".join(ranges[k:k + 100])))
    return out


def read_sizes(path):
    sizes = {}
    if not path or not os.path.exists(path):
        return sizes
    with open(path) as fh:
        for line in fh:
            f = line.rstrip("\n").split("\t")
            try:
                sizes[f[0]] = tuple(float(x) for x in f[1:])
            except ValueError:
                continue
    return sizes


PENDING_DIR = os.environ.get("RIGHTSIZE_PENDING_DIR") or os.path.join(os.path.expanduser("~"), ".rightsize_pending")


def is_refusal(msg):
    """Slurm refused the request because of a limit (submit limit, QOS policy), not because of a mistake."""
    return bool(re.search(r"QOSMaxSubmit|violates accounting/QOS policy|job submit limit|AssocMaxSubmit", msg or ""))


def record_pending(a, reason):
    """Keep a refused watch/apply attempt for catchup (one record per array, the newest wins)."""
    try:
        if not os.path.isdir(PENDING_DIR):
            os.makedirs(PENDING_DIR)
        args = dict(vars(a))
        for k in ("log", "logdir", "sizes"):
            if args.get(k):
                args[k] = os.path.abspath(args[k])
        rec = {"array": a.array, "since": time.strftime("%F %T"), "reason": (reason or "").strip()[:200], "args": args}
        path = os.path.join(PENDING_DIR, "%s.json" % a.array)
        with open(path + ".tmp", "w") as fh:
            json.dump(rec, fh)
        os.rename(path + ".tmp", path)
        return path
    except (OSError, IOError) as e:
        print("rightsize: could not record the refused attempt (%s)" % e)
        return ""


def log_line(path, fields):
    new = not os.path.exists(path)
    with open(path, "a") as fh:
        if new:
            fh.write("date\tarray\tmeasured_on\tn_completed\tmax_elapsed_h\tmax_rss_gb\tn_pending\told_time_min\t"
                     "new_time_min\told_mem_mb\tnew_mem_mb\taction\n")
        fh.write("\t".join(str(x) for x in fields) + "\n")


def apply(a):
    jobs = sorted(set([a.array] + [j for j in a.measure.split(",") if j]))
    done = measure(jobs, a.min_task_min * 60)
    stamp = time.strftime("%F %T")
    pend = pending(a.array)
    if not pend:
        log_line(a.log, [stamp, a.array, ",".join(jobs), len(done), "", "", 0, "", "", "", "", "no pending tasks"])
        print("no pending tasks")
        return 0
    old_t, old_m = max(p[1] for p in pend), max(p[2] for p in pend)
    if len(done) < a.min_done:
        log_line(a.log, [stamp, a.array, ",".join(jobs), len(done), "", "", len(pend), old_t, "", old_m, "",
                         "too few completed tasks (< %d): unchanged" % a.min_done])
        print("only %d completed tasks (< %d): nothing changed" % (len(done), a.min_done))
        return 0
    max_el = max(e for e, _ in done.values())
    max_rss = max(r for _, r in done.values())
    new_t = max(a.min_time_min, int(math.ceil(a.time_factor * max_el / 60.0 / 15.0)) * 15)
    new_m = max(a.min_mem_gb, int(math.ceil(a.mem_factor * max_rss + a.mem_margin_gb))) * 1024
    # size guard: a pending task is covered when one measured task is at least as large in every column
    sizes = read_sizes(a.sizes)
    measured_sizes = [sizes[k] for k in done if k in sizes]
    def covered(task):
        if not a.sizes:
            return True
        s = sizes.get(task)
        if s is None:
            return False
        return any(len(m) == len(s) and all(x <= y for x, y in zip(s, m)) for m in measured_sizes)
    groups, n_uncovered = {}, 0
    for task, t, m in pend:
        if not covered(task):
            n_uncovered += 1
            continue
        key = (new_t if t > new_t else None, new_m if m > new_m else None)
        if key != (None, None):
            groups.setdefault(key, []).append(task)
    action, n_low, refused = [], 0, ""
    for (gt, gm), tasks in sorted(groups.items(), key=lambda kv: str(kv[0])):
        fields = []
        if gt is not None:
            fields.append("TimeLimit=%d:%02d:00" % (gt // 60, gt % 60))
        if gm is not None:
            fields.append("MinMemoryNode=%d" % gm)
        for ids in compress(tasks):
            if a.dry_run:
                continue
            rc, out, err = sh(["scontrol", "update", "JobId=%s" % ids] + fields)
            if rc != 0:
                action.append("scontrol failed for %s: %s" % (ids, (err or out).strip()[:150]))
                if is_refusal(err or out):
                    refused = (err or out).strip()
        n_low += len(tasks)
        action.append("%d tasks %s" % (len(tasks), " ".join(fields)))
    if n_uncovered:
        action.append("%d tasks larger than every measured task kept" % n_uncovered)
    if a.dry_run and n_low:
        action.append("dry run")
    if refused:
        record_pending(a, refused)
        action.append("refused by Slurm: recorded for catch-up")
    msg = "; ".join(action) or "already small enough: unchanged"
    log_line(a.log, [stamp, a.array, ",".join(jobs), len(done), "%.2f" % (max_el / 3600.0), "%.1f" % max_rss,
                     len(pend), old_t, new_t, old_m, new_m, msg])
    print("%s: %d completed (max %.2f h, %.1f GB) -> %s" % (a.array, len(done), max_el / 3600.0, max_rss, msg))
    return 3 if refused else 0


def spread(items, n):
    """n items spread evenly over the list (first and last included)."""
    if len(items) <= n:
        return items
    if n <= 1:
        return items[:1]
    return [items[int(round(k * (len(items) - 1) / float(n - 1)))] for k in range(n)]


def watch(a):
    catchup(quiet=True)   # an array submission is also a moment to retry the refused attempts of earlier arrays
    submit_watcher(a)
    return 0


def submit_watcher(a):
    """Submit the apply job of a.array; (True, message) when submitted or not needed, (False, reason) when refused."""
    jobs = sorted(set([a.array] + [j for j in a.measure.split(",") if j]))
    n_done = len(measure(jobs, a.min_task_min * 60)) if len(jobs) > 1 else 0
    me = os.path.abspath(__file__)
    passthru = ["--array", a.array, "--measure", ",".join(jobs), "--log", a.log, "--min-done", str(a.min_done),
                "--time-factor", str(a.time_factor), "--mem-factor", str(a.mem_factor),
                "--mem-margin-gb", str(a.mem_margin_gb), "--min-time-min", str(a.min_time_min),
                "--min-mem-gb", str(a.min_mem_gb), "--min-task-min", str(a.min_task_min)]
    if a.sizes:
        passthru += ["--sizes", os.path.abspath(a.sizes)]
    cmd = ["sbatch", "--parsable", "--job-name=rightsize", "--partition", a.partition, "--time=00:15:00",
           "--cpus-per-task=1", "--mem=1G", "--requeue", "--output", os.path.join(a.logdir, "rightsize_%j.out")]
    if n_done < a.min_done:
        first = spread([t for t in a.first_tasks.split(",") if t], a.after)
        if not first:
            print("rightsize: no task ids given, nothing submitted")
            return True, "no task ids"
        cmd.append("--dependency=afterany:" + ":".join("%s_%s" % (a.array, t) for t in first))
        when = "after tasks %s of %s finish" % (",".join(first), a.array)
    else:
        when = "now (%d completed tasks in earlier arrays)" % n_done
    cmd += ["--wrap", "python3 %s apply %s" % (me, " ".join(passthru))]
    rc, out, err = sh(cmd)
    if rc != 0:
        reason = (err or out).strip()
        if is_refusal(reason) and record_pending(a, reason):
            print("rightsize: sbatch refused (%s); recorded in %s, retried automatically when a pipeline job ends or "
                  "the next array is submitted (rightsize_array.py catchup)" % (reason[:120], PENDING_DIR))
        else:
            print("rightsize: sbatch failed (%s); the array keeps its requests" % reason[:200])
        return False, reason
    print("rightsize: job %s lowers the pending requests of %s %s (log %s)" % (out.strip(), a.array, when, a.log))
    return True, "job %s" % out.strip()


def live_tasks(array):
    """Task numbers of the array that are still pending or running."""
    rc, out, _ = sh(["squeue", "-h", "-r", "-j", array, "-o", "%i"])
    return sorted(set(i.partition("_")[2] for line in out.splitlines() for i in expand_ids(line.strip()) if "_" in i),
                  key=int)


def catchup(quiet=False, force=False):
    """Retry the refused attempts recorded in PENDING_DIR (see the module help)."""
    recs = sorted(glob.glob(os.path.join(PENDING_DIR, "*.json")))
    if not recs:
        return 0
    say = (lambda *x: None) if quiet else print
    stamp_file = os.path.join(PENDING_DIR, ".last_try")
    every = int(os.environ.get("RIGHTSIZE_CATCHUP_EVERY", "600"))
    try:
        if not force and os.path.exists(stamp_file) and time.time() - os.path.getmtime(stamp_file) < every:
            say("catchup: last try less than %d s ago" % every)
            return 0
        with open(stamp_file, "w") as fh:
            fh.write(time.strftime("%F %T\n"))
    except (OSError, IOError):
        return 0
    limit = int(os.environ.get("RIGHTSIZE_SUBMIT_LIMIT", "2000"))
    rc, out, _ = sh(["squeue", "--me", "-h", "-r", "-o", "%i"])
    n_mine = len(out.splitlines()) if rc == 0 else limit
    if n_mine >= limit - 5:
        say("catchup: %d jobs queued (submit limit %d): %d record(s) wait" % (n_mine, limit, len(recs)))
        return 0
    for path in recs:
        claim = "%s.claim%d" % (path, os.getpid())
        try:
            os.rename(path, claim)   # atomic: two jobs ending at the same time never retry the same record twice
        except OSError:
            continue
        try:
            with open(claim) as fh:
                rec = json.load(fh)
            a = argparse.Namespace(**rec["args"])
        except (OSError, IOError, ValueError, KeyError, TypeError):
            os.rename(claim, path + ".bad")
            continue
        now = time.strftime("%F %T")
        if not pending(a.array):
            log_line(a.log, [now, a.array, a.measure, "", "", "", 0, "", "", "", "",
                             "catch-up: no pending task left (record since %s dropped)" % rec.get("since", "")])
            os.remove(claim)
            say("catchup: %s has no pending task left; record dropped" % a.array)
            continue
        jobs = sorted(set([a.array] + [j for j in (a.measure or "").split(",") if j]))
        if len(measure(jobs, a.min_task_min * 60)) >= a.min_done:
            a.measure = ",".join(jobs)
            ok = apply(a) != 3   # apply writes a new record itself when it is refused again
            os.remove(claim)
            say("catchup: %s applied now%s" % (a.array, "" if ok else " (refused again, kept)"))
            continue
        a.first_tasks = ",".join(live_tasks(a.array))
        ok, msg = submit_watcher(a)   # a refusal writes a new record itself
        os.remove(claim)
        if ok:
            log_line(a.log, [now, a.array, a.measure, "", "", "", "", "", "", "", "",
                             "catch-up: watcher %s (refused since %s)" % (msg, rec.get("since", ""))])
        say("catchup: %s watcher %s" % (a.array, msg if ok else "refused again, kept"))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["watch", "apply", "catchup"])
    if len(sys.argv) > 1 and sys.argv[1] == "catchup":
        return catchup(force="--force" in sys.argv[2:])
    ap.add_argument("--array", required=True)
    ap.add_argument("--measure", default="")
    ap.add_argument("--first-tasks", default="")
    ap.add_argument("--after", type=int, default=10)
    ap.add_argument("--log", required=True)
    ap.add_argument("--logdir", default=".")
    ap.add_argument("--partition", default="normal")
    ap.add_argument("--sizes", default="", help="tsv '<jobid>_<task>\\t<size>...': lower only tasks covered by a "
                                                "measured task (see above)")
    ap.add_argument("--min-done", type=int, default=5)
    ap.add_argument("--time-factor", type=float, default=2.0)
    ap.add_argument("--mem-factor", type=float, default=1.5)
    ap.add_argument("--mem-margin-gb", type=float, default=2.0)
    ap.add_argument("--min-time-min", type=int, default=60)
    ap.add_argument("--min-mem-gb", type=int, default=4)
    ap.add_argument("--min-task-min", type=int, default=10, help="ignore COMPLETED tasks shorter than this (skips)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    return watch(a) if a.mode == "watch" else apply(a)


if __name__ == "__main__":
    sys.exit(main())

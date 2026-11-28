#!/usr/bin/env python3
"""fMRI: input table of common/failure_review.py from run_all/auto_batch_<stamp>_failures.tsv (written by
tools/auto_batch.py): every session with decision review / max_rounds, its fMRIPrep task log, the newest crash files
of its run directory, and its raw images (every T1w, the first BOLD) from BIDS_DIR.
A session whose array task (last_task) only logged "<tag> is being processed by task <id>; this task ... exits without
running" was run by the lock holder (a bigmem pack job or another array task; 2026-11-19, ExampleStudy): its first log is the
holder's log, named in log_hint ("lock holder <id> (<log file>): ...", tools/auto_batch.py) or found from the lock line
in the head of the array log (fmriprep_pack_<id>_<tag>.out for a pack, fmriprep_<array>_<task>.out for a task), then
the one-line array log, then the pack's own log fmriprep_pack_<id>.out (slot exit lines, time limit). Logs are never
read here except the first 64 KB of an array log; common/failure_review.py copies only the tail of each (pack logs
reach 1.7 GB).
Usage: failure_review_input.py --failures <tsv> --data-root <DATA_ROOT> --bids <BIDS_DIR> --out <input.tsv>
"""
import argparse
import csv
import glob
import os
import re
import sys

from auto_batch import lock_holder   # same rule as the classification (bounded head read of the array log)

HINT_HOLDER = re.compile(r"^lock holder (\S+) \(([^()\s]+)\): ")


def holder_log(logdir, holder, tag):
    """log of the session as the lock holder ran it: array task "<array>_<task>" or pack job id"""
    if "_" in holder:
        return os.path.join(logdir, f"fmriprep_{holder}.out")
    return os.path.join(logdir, f"fmriprep_pack_{holder}_{tag}.out")


def session_logs(logdir, last_task, hint, tag):
    """[holder log, array log, pack log] for a session left to a lock holder, else [array log]"""
    job, _, task = last_task.partition("_")
    arr = os.path.join(logdir, f"fmriprep_{job}_{task}.out")
    m = HINT_HOLDER.match(hint or "")
    if m:
        holder, log = m.group(1), os.path.join(logdir, os.path.basename(m.group(2)))
    else:
        # no holder in the hint (failures TSV written before 2026-11-19): follow the lock lines, at most 3 steps
        holder, log, seen, nxt = None, arr, {last_task}, lock_holder(arr)
        while nxt and nxt[1] not in seen and len(seen) <= 3:
            holder, log = nxt[1], holder_log(logdir, nxt[1], nxt[0] or tag)
            seen.add(holder)
            nxt = lock_holder(log)
        if holder is None:
            return [arr]
    logs = [log, arr]
    if "_" not in holder:
        logs.append(os.path.join(logdir, f"fmriprep_pack_{holder}.out"))
    return logs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--failures", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--bids", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    last = {}
    if os.path.isfile(a.failures):
        for r in csv.DictReader(open(a.failures), delimiter="\t"):
            last[(r["sub"], r["ses"])] = r          # newest decision per session
    logdir = os.path.join(a.data_root, "logs")
    rows = []
    for (sub, ses), r in sorted(last.items()):
        if r["decision"] not in ("review", "max_rounds"):
            continue
        tag = f"sub-{sub}_ses-{ses}"
        logs = session_logs(logdir, r["last_task"], r.get("log_hint", ""), tag)
        crash = sorted(glob.glob(os.path.join(a.data_root, "fmriprep_ses", tag, f"sub-{sub}", "log", "*", "crash-*")),
                       key=os.path.getmtime)[-3:]
        logs += crash
        d = os.path.join(a.bids, f"sub-{sub}", f"ses-{ses}")
        imgs = sorted(glob.glob(os.path.join(d, "anat", "*_T1w.nii*")))[:2] + \
            sorted(glob.glob(os.path.join(d, "func", "*_bold.nii*")))[:1]
        rows.append({"item": tag, "decision": r["decision"], "last_state": r["last_state"],
                     "log_hint": r.get("log_hint", ""), "logs": ";".join(logs), "images": ";".join(imgs)})
    with open(a.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["item", "decision", "last_state", "log_hint", "logs", "images"], delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} sessions for the failure review")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""The status file of the daily check, the same in every lab pipeline (common/README.md rules 9 and 16).

  status_report.py --out <reports>/<DS>_<prefix>_status.txt --pipeline <fMRI|DWI|EEG|FLAIR|...> --dataset <DS>
      [--round <n>] [--line "<key>: <value>"] ... [--paused "<why>"] [--next "<what happens next>"]
      [--check "<what a person checks>"] ... [--append]

File name: common/sched.sh sched_status_file (<DS>_<prefix>_status.txt, prefix = the Box prefix: rest, dwi, eeg,
flair). Layout (a person or the assistant reads it once a day):
  <PIPELINE> <DS> status, <date time>[, round <n>]
  UPLOAD NOT SUBMITTED: ...        only when Slurm refused an upload job of this dataset on every allowed partition
                                   (common/sched.sh sched_submit_upload: marker <DS>_<prefix>_upload_not_submitted.tsv
                                   next to this file), plus one line when other uploads of the user were refused (the
                                   user's list UPLOAD_MARKER_ALL, default $SCRATCH/box_upload_logs/upload_not_submitted.tsv)
  <key>: <value>                   one line each (counts, finished, QC, retries, batches, paths)
  PAUSED: <why>                    only when nothing more runs by itself (e.g. job cap full): rerun run_all.sh
  NEXT: <what happens next>
  TO CHECK:                        what a person still has to look at
    - ...
Written through a temporary name (a kill never leaves half a file). --append adds the lines to an existing report
(e.g. the DWI step report of tools/make_report.sh) instead of replacing it. Python 3.6, standard library only.
"""
import argparse
import os
import time


def read_marker(path):
    """Rows of an upload marker (common/sched.sh sched_submit_upload) as dicts by its header line; [] when missing."""
    try:
        with open(path) as fh:
            lines = [l.rstrip("\n") for l in fh if l.strip()]
    except (IOError, OSError):
        return []
    if not lines:
        return []
    head = lines[0].split("\t")
    return [dict(zip(head, l.split("\t"))) for l in lines[1:]]


def upload_lines(out):
    """UPLOAD NOT SUBMITTED lines and TO CHECK items for the status file <out> (2026-11-16, NACC: a refused upload job
    was only a log line and stayed unnoticed for 6 h)."""
    base = out[:-len("_status.txt")] if out.endswith("_status.txt") else out
    own = base + "_upload_not_submitted.tsv"
    allf = os.environ.get("UPLOAD_MARKER_ALL") or (
        os.path.join(os.environ["SCRATCH"], "box_upload_logs", "upload_not_submitted.tsv") if os.environ.get("SCRATCH") else "")
    lines, checks = [], []
    rows = read_marker(own)
    for r in rows:
        lines.append("UPLOAD NOT SUBMITTED: %s, %s: refused on every allowed partition (%s); command in %s"
                     % (r.get("key", "?"), r.get("time", "?"), r.get("refused", "?"), own))
    if rows:
        checks.append("submit the refused upload job(s) again: retry_command in %s (it removes the line), then check "
                      "the upload log" % own)
    if allf and os.path.abspath(allf) != os.path.abspath(own):
        keys = set(r.get("key") for r in rows)
        other = [r for r in read_marker(allf) if r.get("key") not in keys
                 and os.path.abspath(r.get("status_file", "-")) != os.path.abspath(out)]
        if other:
            lines.append("UPLOAD NOT SUBMITTED (other uploads of this user): %d, e.g. %s; list %s"
                         % (len(other), other[0].get("key", "?"), allf))
    return lines, checks


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pipeline", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--round")
    ap.add_argument("--line", action="append", default=[])
    ap.add_argument("--paused")
    ap.add_argument("--next")
    ap.add_argument("--check", action="append", default=[])
    ap.add_argument("--append", action="store_true")
    a = ap.parse_args()
    head = "%s %s status, %s%s" % (a.pipeline, a.dataset, time.strftime("%Y-%m-%d %H:%M:%S"),
                                   ", round %s" % a.round if a.round not in (None, "") else "")
    up, up_check = upload_lines(a.out)
    lines = [head] + up + [x for x in a.line if x]
    if a.paused:
        lines.append("PAUSED: " + a.paused)
    if a.next:
        lines.append("NEXT: " + a.next)
    checks = up_check + a.check
    if checks:
        lines.append("TO CHECK:")
        lines += ["  - " + c for c in checks if c]
    text = "\n".join(lines) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    if a.append and os.path.isfile(a.out):
        # lines sched_submit_upload appended to the old text: replaced by the current ones above
        old = [l for l in open(a.out).read().rstrip("\n").split("\n") if not l.startswith("UPLOAD NOT SUBMITTED")]
        text = "\n".join(old).rstrip("\n") + "\n\n" + text
    tmp = a.out + ".part"
    with open(tmp, "w") as fh:
        fh.write(text)
    os.replace(tmp, a.out)
    print(a.out)


if __name__ == "__main__":
    main()

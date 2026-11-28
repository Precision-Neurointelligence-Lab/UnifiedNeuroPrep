#!/usr/bin/env python3
"""Rows of a WMH dataset whose last attempt of a step failed for a reason a rerun fixes (rule 5 of common/README.md,
user 2026-11-10): the finish job (02_finish/finish.sbatch) and run_all.sh add them to the next submission round, outside its
rows, so they are not counted in it; finished and queued sessions are skipped as always.

Source: $LOG_DIR/pipeline_jobs.tsv (date, job name, array id, "rows r1 r2 ...", config; written by submit_array in
lib/common.sh). For every (job name, row) of this config the newest submission counts; its Slurm state (sacct) and log
($LOG_DIR/<name>_<array>_<row>.out/.err) decide with common/retry_policy.py: retry / review (a person decides) /
max_rounds (already submitted 1 + MAX_ROUNDS times). Steps still queued or running are left alone.
Prints the rows to retry as one comma list (empty line when none); --report appends one line per failed step.
With --packet-input <tsv>: the failures a rerun does not fix (review / max_rounds) go into the input table of
common/failure_review.py (pictures of the raw T1w and FLAIR + log excerpts for the AI review, rule 6).
Usage: retry_rows.py --config <sessions.tsv> --logdir <LOG_DIR> [--exclude-rows 1,2,...] [--report <tsv>]
       [--max-rounds 3] [--packet-input <tsv>]
"""
import argparse
import csv
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "common"))
import retry_policy as rp  # noqa: E402


sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from next_batch import done as _wmh_done  # noqa: E402  (the Python copy of lib/common.sh wmh_done)


def held_by_pack(logbase):
    try:
        return "being processed by another live job" in open(logbase + ".out", errors="replace").read()
    except OSError:
        return False


def row_done(conf, r):
    rows = [x for x in csv.DictReader(open(conf), delimiter="\t") if any(v for v in x.values())]
    return 0 < int(r) <= len(rows) and _wmh_done(rows[int(r) - 1]["base"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--logdir", required=True)
    ap.add_argument("--exclude-rows", default="", help="rows of the current round (already selected)")
    ap.add_argument("--report")
    ap.add_argument("--max-rounds", type=int, default=rp.MAX_ROUNDS)
    ap.add_argument("--packet-input", help="write review / max_rounds failures as input of common/failure_review.py")
    a = ap.parse_args()
    conf = os.path.realpath(a.config)
    jobs_tsv = os.path.join(a.logdir, "pipeline_jobs.tsv")
    last, count = {}, {}            # (name, row) -> array id of the newest submission; number of submissions
    if os.path.isfile(jobs_tsv):
        for line in open(jobs_tsv, errors="replace"):
            f = line.rstrip("\n").split("\t")
            if len(f) < 5 or os.path.realpath(f[4]) != conf or not f[3].startswith("rows "):
                continue
            for r in f[3][5:].split():
                key = (f[1], r)
                last[key] = f[2]
                count[key] = count.get(key, 0) + 1
    skip = set(x for x in a.exclude_rows.split(",") if x)
    states = rp.last_states(last.values())
    rows, out = set(), []
    for (name, r), jid in sorted(last.items()):
        if r in skip:
            continue
        st = states.get(f"{jid}_{r}", "unknown")
        base = os.path.join(a.logdir, f"{name}_{jid}_{r}")
        if st == "COMPLETED" and held_by_pack(base) and not row_done(conf, r):
            # 2026-11-14: the task left because a bigmem pack held the row ("being processed by another live job") and
            # ended COMPLETED; when that pack slot was killed later, nothing retried the row (pack attempts are not in
            # pipeline_jobs.tsv). Not finished now -> a normal retry.
            out.append((name, r, f"{jid}_{r}", st, "retry", "row was held by a pack that did not finish it"))
            rows.add(r)
            continue
        if st == "COMPLETED" or st in rp.ALIVE_STATES:
            continue
        hint, fixable, infra = rp.log_scan([base + ".out", base + ".err"])
        dec = rp.decide(st, fixable, count[(name, r)] - 1, a.max_rounds, infra)
        out.append((name, r, f"{jid}_{r}", st, dec, hint))
        if dec in ("retry", "retry_clean"):
            rows.add(r)
        if dec == "retry_clean":   # 2026-11-14: the session job drops its statistics stamps first (wmh_session.sbatch)
            os.makedirs(os.path.join(a.logdir, "clean_work"), exist_ok=True)
            open(os.path.join(a.logdir, "clean_work", f"{name}_{r}"), "a").close()
    if a.report and out:
        new = not os.path.isfile(a.report)
        with open(a.report, "a") as fh:
            if new:
                fh.write("time\tstep\trow\tlast_task\tlast_state\tdecision\tlog_hint\n")
            now = time.strftime("%F %T")
            for name, r, tid, st, dec, hint in out:
                fh.write(f"{now}\t{name}\t{r}\t{tid}\t{st}\t{dec}\t{hint}\n")
    if a.packet_input:
        cfg = list(csv.DictReader(open(conf), delimiter="\t"))
        with open(a.packet_input, "w", newline="") as fh:
            w = csv.writer(fh, delimiter="\t")
            w.writerow(["item", "decision", "last_state", "log_hint", "logs", "images"])
            for name, r, tid, st, dec, hint in out:
                if dec not in ("review", "max_rounds"):
                    continue
                c = cfg[int(r) - 1] if 0 < int(r) <= len(cfg) else {}
                imgs = [p for p in (c.get("t1", ""), c.get("flair", "")) if p]
                jid = tid.split("_")[0]
                base = os.path.join(a.logdir, f"{name}_{jid}_{r}")
                sl = os.path.join(c.get("base", ""), "logs")
                logs = [f"{base}.out", f"{base}.err", os.path.join(sl, "lstai.log"), os.path.join(sl, "freesurfer.log")]
                item = f"sub-{c.get('sub', '')}_ses-{c.get('ses', '')}" if c else f"row{r}"
                w.writerow([item, dec, st, hint, ";".join(logs), ";".join(imgs)])
    print(",".join(sorted(rows, key=int)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

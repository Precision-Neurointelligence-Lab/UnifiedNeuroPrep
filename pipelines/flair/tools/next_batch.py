#!/usr/bin/env python3
"""done(): the Python copy of lib/common.sh wmh_done (used by tools/retry_rows.py and 03_box_package).

Since 2026-11-14 the AUTO_BATCH batches of run_all.sh and the finish job come from the shared common/batch_items.py
(common/sched.sh sched_next_batch, the same in every lab pipeline). The command below is the older batch rule, kept
for reference only:
  next_batch.py --config <sessions.tsv> --rows-file <file> --logdir <LOG_DIR> --n <batch size> --room <free jobs>

--rows-file: the rows this run should process (comma or newline separated; written by run_all.sh after the pre-flight).
Submitted = any row of a wmh_<DS> submission of this config in $LOG_DIR/pipeline_jobs.tsv (failures of earlier rounds
are not taken again here: a rerun-fixable one comes back through tools/retry_rows.py, the others stay for a person).
Finished = the outputs lib/common.sh wmh_done checks. Prints the rows as one comma list (empty line when none), then
LEFT=<rows still left after this batch>.
"""
import argparse
import csv
import os
import re


def done(base):
    b = base
    need = ["regional_stats/wmh_summary.csv", "regional_stats/wmh_bullseye_stats.csv", "regional_stats/wmh_jhu_stats.csv",
            "regional_stats/wmh_mni_lobar_stats.csv", "registrations/step3_method.txt"]
    if not all(os.path.getsize(os.path.join(b, f)) > 0 if os.path.exists(os.path.join(b, f)) else False for f in need):
        return False
    try:
        st, s3, qj = (os.path.join(b, *x) for x in (("lst_ai", "lst_ai_method.txt"), ("registrations", "step3_method.txt"),
                                                     ("qc", "qc_metrics.json")))
        return ('"qc_complete": "PASS"' in open(qj).read() and "greedy_affine_jitter=0" in open(st).read().split()
                and os.path.getmtime(s3) >= os.path.getmtime(st) and os.path.getmtime(qj) >= os.path.getmtime(s3))
    except OSError:
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--rows-file", required=True)
    ap.add_argument("--logdir", required=True)
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--room", type=int, required=True)
    a = ap.parse_args()
    conf = os.path.realpath(a.config)
    ds = re.sub(r"_sessions\.tsv$", "", os.path.basename(conf))
    rows = list(csv.DictReader(open(conf), delimiter="\t"))
    sel = [int(x) for x in re.split(r"[,\s]+", open(a.rows_file).read()) if x.strip()]
    submitted = set()
    jt = os.path.join(a.logdir, "pipeline_jobs.tsv")
    if os.path.isfile(jt):
        for line in open(jt, errors="replace"):
            f = line.rstrip("\n").split("\t")
            if len(f) >= 5 and f[1] == f"wmh_{ds}" and os.path.realpath(f[4]) == conf and f[3].startswith("rows "):
                submitted |= {int(r) for r in f[3][5:].split()}
    left = [r for r in sel if r not in submitted and 0 < r <= len(rows) and not done(rows[r - 1]["base"])]
    take = left[:max(0, min(a.n, a.room))]
    print(",".join(str(r) for r in take))
    print(f"LEFT={len(left) - len(take)}")


if __name__ == "__main__":
    main()

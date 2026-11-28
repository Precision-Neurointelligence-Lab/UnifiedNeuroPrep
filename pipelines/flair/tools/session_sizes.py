#!/usr/bin/env python3
"""Size of every row (session) of a WMH array, for tools/rightsize_array.py --sizes (as the DWI pipeline's
scan_sizes.py).

  session_sizes.py --config <DATASET>_sessions.tsv --array <job id> --rows 1,2,5   >> $LOG_DIR/task_sizes.tsv

One line per array task: "<jobid>_<row>\t<T1w bytes>\t<FLAIR bytes>" (os.stat only). recon-all grows with the T1w,
LST-AI and the registrations with the FLAIR, so a pending task is only right-sized when a finished task of the same
step was at least as large in both. Python 3.6 compatible.
"""
import argparse
import csv
import os


def size(p):
    try:
        return os.stat(p).st_size
    except OSError:
        return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--array", required=True)
    ap.add_argument("--rows", required=True)
    a = ap.parse_args()
    want = set(int(r) for r in a.rows.split(",") if r.strip())
    rows = [r for r in csv.DictReader(open(a.config), delimiter="\t") if r.get("sub")]
    for n, r in enumerate(rows, 1):
        if n in want:
            print("%s_%d\t%d\t%d" % (a.array, n, size(r["t1"]), size(r["flair"])))


if __name__ == "__main__":
    main()

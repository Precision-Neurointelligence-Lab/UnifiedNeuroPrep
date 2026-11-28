#!/usr/bin/env python3
"""AUTO_BATCH of every lab pipeline (common/README.md rules 5 and 16): the next batch of a run's items.

  batch_items.py --items <file> --submitted <file> --n <batch size> --room <free jobs> [--per <jobs per item>] [--dry-run]

--items: the run's selection in order (one item per line or comma separated: config rows, sessions, subjects), written
         by run_all.sh after the pre-flight, the exclusions and the finished items.
--submitted: the items this run has already submitted (one per line). The chosen items are appended (not with
         --dry-run), so a requeued finish job or a second call never takes them again. A failure of a submitted item
         comes back through the pipeline's retries (common/retry_policy.py), never through a new batch.
--room: free jobs under the job cap (common/sched.sh sched_room); --per: jobs one item needs (e.g. 2 when a session
         submits two arrays), so at most room // per items are taken.
Prints the items as one comma list (empty line when none), then LEFT=<items still left after this batch>.
Python 3.6, standard library only.
"""
import argparse
import os
import re


def read_items(path):
    if not path or not os.path.isfile(path):
        return []
    return [x for x in re.split(r"[,\s]+", open(path).read()) if x]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--items", required=True)
    ap.add_argument("--submitted", required=True)
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--room", type=int, required=True)
    ap.add_argument("--per", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    done = set(read_items(a.submitted))
    seen, left = set(), []
    for x in read_items(a.items):
        if x not in done and x not in seen:
            seen.add(x)
            left.append(x)
    take = left[:max(0, min(a.n, a.room // max(1, a.per)))]
    if take and not a.dry_run:
        with open(a.submitted, "a") as fh:
            fh.write("".join(x + "\n" for x in take))
    print(",".join(take))
    print("LEFT=%d" % (len(left) - len(take)))


if __name__ == "__main__":
    main()

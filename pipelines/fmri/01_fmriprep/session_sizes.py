#!/usr/bin/env python3
"""Size of every session of an fMRIPrep array, for tools/rightsize_array.py --sizes.

  session_sizes.py --bids <BIDS_DIR> --list <session list part> --array <job id>   >> subject_lists/task_sizes.tsv

One line per array task: "<jobid>_<task>\t<T1w bytes>\t<BOLD bytes>", the summed file sizes of the session's raw T1w
and BOLD images (os.stat only, no file is read; symlinks are followed). Run time and memory of a session grow with
both (several or high-resolution T1w for recon-all, long or many runs for the BOLD part), so a pending task is only
right-sized when a finished task was at least as large in both columns. Python 3.6 compatible.
"""
import argparse
import glob
import os


def total(pattern):
    n = 0
    for p in glob.glob(pattern):
        try:
            n += os.stat(p).st_size
        except OSError:
            pass
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bids", required=True)
    ap.add_argument("--list", required=True, help='session list, "<sub> <ses> <n_bold>" per line (task i = line i)')
    ap.add_argument("--array", required=True)
    a = ap.parse_args()
    with open(a.list) as fh:
        for i, line in enumerate(fh, 1):
            f = line.split()
            if len(f) < 2:
                continue
            d = os.path.join(a.bids, "sub-" + f[0], "ses-" + f[1])
            t1 = total(os.path.join(d, "anat", "*_T1w.nii*"))
            bold = total(os.path.join(d, "func", "*_bold.nii*"))
            print("%s_%d\t%d\t%d" % (a.array, i, t1, bold))


if __name__ == "__main__":
    main()

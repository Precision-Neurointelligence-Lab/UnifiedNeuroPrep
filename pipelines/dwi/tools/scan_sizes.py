#!/usr/bin/env python3
"""Size of every row (scan) of a DWI array, for tools/rightsize_array.py --sizes.

  scan_sizes.py --config config/<DATASET>_sessions.tsv --array <job id> --rows 1,2,5   >> $LOG_DIR/task_sizes.tsv

One line per array task (array index = config row, header excluded, empty lines skipped, as lib/common.sh read_row):
"<jobid>_<row>\t<T1w bytes>\t<DWI bytes>", the summed file sizes of the session's raw T1w and DWI images (os.stat
only, no file is read; symlinks are followed). Run time and memory of every step grow with these (recon-all with the
T1w, QSIPrep / QSIRecon / SC with the number and size of the DWI volumes), so a pending task is only right-sized when
a finished task of the same step was at least as large in both columns. Python 3.6 compatible.
"""
import argparse
import glob
import os


def expand(p):
    for var in ("SCRATCH", "GROUP_HOME", "HOME", "OAK"):
        p = p.replace("$" + var, os.environ.get(var, ""))
    return p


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
    ap.add_argument("--config", required=True)
    ap.add_argument("--array", required=True)
    ap.add_argument("--rows", required=True, help="comma-separated rows of this array")
    a = ap.parse_args()
    want = set(int(r) for r in a.rows.split(",") if r.strip())
    rows = []
    with open(a.config) as fh:
        for i, line in enumerate(fh):
            if i == 0 or not line.strip():
                continue
            rows.append(line.rstrip("\n").split("\t"))
    for n, f in enumerate(rows, 1):
        if n not in want or len(f) < 3:
            continue
        d = os.path.join(expand(f[2]), "sub-" + f[0], "ses-" + f[1])
        t1 = total(os.path.join(d, "anat", "*_T1w.nii*"))
        dwi = total(os.path.join(d, "dwi", "*_dwi.nii*"))
        print("%s_%d\t%d\t%d" % (a.array, n, t1, dwi))


if __name__ == "__main__":
    main()

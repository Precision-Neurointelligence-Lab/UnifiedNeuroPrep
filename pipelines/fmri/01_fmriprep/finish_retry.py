#!/usr/bin/env python3
"""After retry_run.sbatch: for every retried run that produced its preprocessed BOLD AND reused the session's
anatomy (any T1w->MNI152NLin6Asym transform it wrote is byte-identical to the session's), copy that run's func
files and figures into $FMRIPREP_DIR/sub-X/ses-Y and move its row from $DATA_ROOT/excluded_runs.tsv to
excluded_runs_resolved.tsv. Files of the same run already there (e.g. partial outputs of a first attempt that crashed
late) are first moved to $DATA_ROOT/fmriprep_retry/<rtag>/replaced_<YYYYmmdd_HHMMSS>/ (relative paths kept), so two
attempts are never mixed; nothing is overwritten and files of other runs are not touched. Runs that failed again stay
excluded and nothing is moved.
usage: finish_retry.py <list>    (environment: DATA_ROOT, FMRIPREP_DIR; list lines "<sub> <ses> <entity>=<value> ...")
"""
import csv
import datetime
import filecmp
import glob
import os
import re
import shutil
import sys

root, fmriprep = os.environ["DATA_ROOT"], os.environ["FMRIPREP_DIR"]
BIDS_KEY = {"acquisition": "acq", "task": "task", "run": "run", "direction": "dir", "echo": "echo"}
# entities that identify a BOLD run in a file name (space/res/desc/from/to/mode/... describe the output kind)
RUN_ENTS = ("task", "acq", "ce", "rec", "dir", "run", "echo", "part")
STAMP = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")


def run_id(fname):
    """The run a file belongs to: its run-identifying entities, run/echo numbers without zero padding."""
    ids = []
    for tok in os.path.basename(fname).split("_"):
        k, sep, v = tok.partition("-")
        if sep and k in RUN_ENTS:
            v = v.split(".", 1)[0]
            ids.append((k, str(int(v)) if k in ("run", "echo") and v.isdigit() else v))
    return tuple(sorted(ids))


ok = []
for line in open(sys.argv[1]):
    if not line.strip():
        continue
    sub, ses, *ents = line.split()
    tag = f"sub-{sub}_ses-{ses}"
    rtag = tag + "_" + "_".join(e.replace("=", "-") for e in ents)
    # one regex per entity; run/echo numbers match with or without zero padding (run-2 = run-02)
    # the lookbehind/lookahead keep whole entities only: run-1 never matches run-10, acq-TR22 never acq-TR2200
    keys = [re.compile(rf"(?<![A-Za-z0-9]){BIDS_KEY.get(k, k)}-0*{int(v)}(?=_|\.|$)" if k in ("run", "echo")
                       else rf"(?<![A-Za-z0-9]){BIDS_KEY.get(k, k)}-{re.escape(v)}(?=_|\.|$)")
            for k, v in (e.split("=", 1) for e in ents)]
    names = [BIDS_KEY.get(k, k) for k, _ in (e.split("=", 1) for e in ents)]
    src = f"{root}/fmriprep_retry/{rtag}/sub-{sub}"
    bolds = [b for b in glob.glob(f"{src}/ses-{ses}/func/*space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz")
             if all(k.search(os.path.basename(b)) for k in keys)]
    if not bolds:
        print(f"{rtag}: no preprocessed BOLD -> stays excluded")
        continue
    xf_ses = f"{fmriprep}/sub-{sub}/ses-{ses}/anat/{tag}_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5"
    xf_new = glob.glob(f"{src}/ses-{ses}/anat/*from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5") + \
             glob.glob(f"{src}/anat/*from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5")
    if any(not filecmp.cmp(x, xf_ses, shallow=False) for x in xf_new):
        print(f"{rtag}: the anatomy was RECOMPUTED (T1w->MNI transform differs) -> not used, stays excluded")
        continue
    dirs = ((f"{src}/ses-{ses}/func", f"{fmriprep}/sub-{sub}/ses-{ses}/func"),
            (f"{src}/figures", f"{fmriprep}/sub-{sub}/figures"))
    lst = lambda d: sorted(f for f in os.listdir(d) if os.path.isfile(f"{d}/{f}")) if os.path.isdir(d) else []
    # the runs this retry produced; existing files of exactly these runs are moved aside before copying (2026-11-19,
    # ExampleStudy: a first attempt that crashed late left preproc BOLD + boldref + transforms without mask/confounds, and
    # a "never overwrite" copy would have added the retry's mask/confounds next to the OLD BOLD)
    runs = {run_id(f) for f in os.listdir(f"{src}/ses-{ses}/func") if all(k.search(f) for k in keys)}
    aside, m = f"{root}/fmriprep_retry/{rtag}/replaced_{STAMP}", 0
    for _, dd in dirs:
        for f in lst(dd):
            if all(k.search(f) for k in keys) and run_id(f) in runs:
                rel = os.path.relpath(f"{dd}/{f}", fmriprep)
                os.makedirs(os.path.dirname(f"{aside}/{rel}"), exist_ok=True)
                shutil.move(f"{dd}/{f}", f"{aside}/{rel}")
                m += 1
    print(f"{rtag}: {m} existing files of this run moved to {aside}" if m else
          f"{rtag}: no existing files of this run in {fmriprep}")
    n = 0
    for sd, dd in dirs:
        os.makedirs(dd, exist_ok=True)
        for f in lst(sd):
            if all(k.search(f) for k in keys) and not os.path.exists(f"{dd}/{f}"):
                shutil.copy2(f"{sd}/{f}", f"{dd}/{f}")
                n += 1
    print(f"{rtag}: {n} files copied into {fmriprep}")
    ok.append((sub, ses, list(zip(names, keys)), {run_id(x) for x in bolds}))

xf, rf = f"{root}/excluded_runs.tsv", f"{root}/excluded_runs_resolved.tsv"
if ok and os.path.exists(xf):
    rows = list(csv.DictReader(open(xf), delimiter="\t"))
    cols = list(rows[0].keys()) if rows else ["sub", "ses", "run", "reason"]
    def solved(r):
        # the run column of excluded_runs.tsv names the run by some of its entities only (e.g. "acq-TR2200_run-01",
        # without task-rest): an entity the row does not mention is not required; every entity it mentions must
        # match the list line where the line names it, and at least one must (2026-11-19, ExampleStudy: task=rest kept a
        # successful retry excluded); and every entity the row names must belong to a run that was actually retried
        # (a retry listed without acq= must not resolve a row "acq-B_run-01" of another acquisition)
        row = set(run_id(r["run"].replace("/", "_")))
        def match(ks, done):
            seen = [(n, k) for n, k in ks if re.search(rf"(^|_){re.escape(n)}-", r["run"])]
            return bool(seen) and all(k.search(r["run"]) for _, k in seen) and any(row <= set(d) for d in done)
        return any(r["sub"] == s and r["ses"] == e and match(ks, done) for s, e, ks, done in ok)
    gone, keep = [r for r in rows if solved(r)], [r for r in rows if not solved(r)]
    if gone:
        new = not os.path.exists(rf)
        with open(rf, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols + ["resolution"], delimiter="\t")
            if new:
                w.writeheader()
            for r in gone:
                w.writerow(dict(r, resolution=f"retried alone {datetime.date.today()} with the session's anatomy"))
        with open(xf, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols, delimiter="\t"); w.writeheader(); w.writerows(keep)
    print(f"excluded_runs.tsv: {len(rows)} -> {len(keep)} rows")

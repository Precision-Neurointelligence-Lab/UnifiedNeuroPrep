#!/usr/bin/env python3
"""Build the post-processing view of an existing fMRIPrep output: symbolic links to the selected runs in
MNI152NLin6Asym res-2 (BOLD, sidecar, brain mask, confounds TSV/JSON) under <dst>/sub-X/ses-Y/func with the pipeline's
naming (a missing session level becomes ses-<--session-if-missing>), plus session markers <dst>/sub-X_ses-Y.html.
The source is never modified. Steps 2-4 then read <dst> exactly like a tree made by step 1.
usage: make_fmriprep_view.py --src DIR --dst DIR [--tasks rest] [--session-if-missing 01]
"""
import argparse, os, re
from pathlib import Path

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("--src", type=Path, required=True); p.add_argument("--dst", type=Path, required=True)
p.add_argument("--tasks", nargs="*", default=None); p.add_argument("--session-if-missing", default="01")
a = p.parse_args()
TAG = "_space-MNI152NLin6Asym_res-2"
n_runs, sessions = 0, set()
for bold in sorted(a.src.glob(f"sub-*/**/*{TAG}_desc-preproc_bold.nii.gz")):
    task = (re.search(r"_task-([A-Za-z0-9]+)", bold.name) or [None, ""])[1]
    if a.tasks and not any(task.startswith(t) for t in a.tasks):
        continue
    prefix = bold.name.split(TAG)[0]
    sub = prefix.split("_")[0]
    m = re.search(r"_ses-([A-Za-z0-9]+)", prefix)
    ses = m.group(1) if m else a.session_if_missing
    new_prefix = prefix if m else prefix.replace(sub, f"{sub}_ses-{ses}", 1)
    out = a.dst / sub / f"ses-{ses}" / "func"; out.mkdir(parents=True, exist_ok=True)
    files = {bold: f"{new_prefix}{TAG}_desc-preproc_bold.nii.gz"}
    for src_suffix, dst_suffix in [(f"{TAG}_desc-preproc_bold.json", f"{TAG}_desc-preproc_bold.json"),
                                   (f"{TAG}_desc-brain_mask.nii.gz", f"{TAG}_desc-brain_mask.nii.gz"),
                                   ("_desc-confounds_timeseries.tsv", "_desc-confounds_timeseries.tsv"),
                                   ("_desc-confounds_timeseries.json", "_desc-confounds_timeseries.json"),
                                   ("_desc-confounds_regressors.tsv", "_desc-confounds_timeseries.tsv"),
                                   ("_desc-confounds_regressors.json", "_desc-confounds_timeseries.json")]:
        s = bold.parent / f"{prefix}{src_suffix}"
        if s.exists():
            files.setdefault(s, f"{new_prefix}{dst_suffix}")
    for s, name in files.items():
        d = out / name
        if not d.exists() and not d.is_symlink():
            os.symlink(s.resolve(), d)
    n_runs += 1; sessions.add((sub, ses))
for sub, ses in sessions:
    mk = a.dst / f"{sub}_ses-{ses}.html"
    if not mk.exists():
        mk.write_text(f"<html><body><p>{sub} ses-{ses}: view of an existing fMRIPrep output ({a.src}); links, no copy.</p></body></html>\n")
dd = a.src / "dataset_description.json"
if dd.exists() and not (a.dst / "dataset_description.json").exists():
    os.symlink(dd.resolve(), a.dst / "dataset_description.json")
print(f"view: {n_runs} runs, {len(sessions)} sessions -> {a.dst}")

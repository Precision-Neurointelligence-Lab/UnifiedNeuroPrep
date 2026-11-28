#!/usr/bin/env python3
"""Check an existing fMRIPrep output (made by anyone) before post-processing it with steps 2-4.

usage: check_fmriprep_output.py <fmriprep_dir> [--tasks rest] [--report out.tsv] [--max-runs N]

Reads file names, JSON sidecars, TSV row counts and NIfTI headers only (no image data). Per BOLD run it records the
output spaces present, the confounds file, the brain mask, TR (sidecar vs header), volumes vs confounds rows, and the
fMRIPrep version (dataset_description.json). Then it decides one action for the whole folder:

  step2     every run has space-MNI152NLin6Asym_res-2: run steps 2-4 directly on this folder (REQUIRE_SESSION_MARKER=0)
  step7     runs exist only in MNI152NLin2009cAsym: convert with step 7 (07_space_to_nlin6), then steps 2-4
  rerun     BOLD only in another space (native/T1w, MNI152NLin6Asym at another resolution, other templates): rerun fMRIPrep
            with --output-spaces MNI152NLin6Asym:res-2 from the raw data
  blocked   problems that need a person first (no confounds, confounds rows != volumes, no TR, no BOLD at all, mixed spaces)

Also reported: CIFTI/surface-only outputs, `--level minimal` outputs (transforms but no preproc BOLD), old confounds
names (desc-confounds_regressors, fMRIPrep < 20.2), whether FreeSurfer/anatomy is present (step 7 and outputs without
anatomy give fMRI only), and template-as-T1w notes found in the dataset (e.g. a pseudo-anatomy note).
Exit code 0 for step2/step7, 2 for rerun, 3 for blocked.
"""
import argparse
import collections
import csv
import gzip
import json
import re
import sys
from pathlib import Path

import nibabel as nib

SPACE_RE = re.compile(r"_space-([A-Za-z0-9]+)(?:_res-([A-Za-z0-9]+))?")
TARGET = ("MNI152NLin6Asym", "2")
CONVERTIBLE = "MNI152NLin2009cAsym"


def run_key(name):
    base = name.split("_desc-preproc_bold")[0]
    return SPACE_RE.sub("", base)


def tr_of(json_path, img):
    tr_json = None
    if json_path.exists():
        try:
            tr_json = json.loads(json_path.read_text()).get("RepetitionTime")
        except Exception:
            pass
    z = img.header.get_zooms()
    tr_hdr = float(z[3]) if len(z) > 3 else None
    if tr_hdr and tr_hdr > 10:
        tr_hdr /= 1000.0
    return tr_json, tr_hdr


def n_rows(tsv):
    with open(tsv, "rb") as f:
        return max(sum(1 for _ in f) - 1, 0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("fmriprep_dir", type=Path)
    p.add_argument("--tasks", nargs="*", default=None, help="Task labels to consider (e.g. rest); default all")
    p.add_argument("--report", type=Path, default=None)
    p.add_argument("--max-runs", type=int, default=0, help="Check headers of at most N runs (0 = all)")
    a = p.parse_args()
    root = a.fmriprep_dir
    if not root.is_dir():
        sys.exit(f"not a directory: {root}")

    version = "unknown"
    dd = root / "dataset_description.json"
    if dd.exists():
        try:
            g = json.loads(dd.read_text()).get("GeneratedBy") or []
            version = ", ".join(f"{x.get('Name')} {x.get('Version')}" for x in g) or "unknown"
        except Exception:
            pass
    notes = [f.name for f in list(root.glob("*NOTE*")) + list(root.parent.glob("*NOTE*")) if f.is_file()]

    bolds = sorted(root.glob("sub-*/**/*_desc-preproc_bold.nii.gz"))
    if a.tasks:   # prefix match on the task label, so "rest" also selects task-restAP / task-restPA
        def task_of(name):
            m = re.search(r"_task-([A-Za-z0-9]+)", name)
            return m.group(1) if m else ""
        bolds = [b for b in bolds if any(task_of(b.name).startswith(t) for t in a.tasks)]
    runs = collections.OrderedDict()
    for b in bolds:
        m = SPACE_RE.search(b.name)
        space = (m.group(1), m.group(2) or "native-res") if m else ("T1w/native", "-")
        runs.setdefault((b.parent, run_key(b.name)), {})[space] = b
    n_cifti = len(list(root.glob("sub-*/**/*_bold.dtseries.nii")))
    n_xfm = len(list(root.glob("sub-*/**/*_from-boldref_to-T1w*_xfm.txt")))
    has_fs = (root / "sourcedata" / "freesurfer").is_dir() or any(root.glob("sub-*/**/*_hemi-L_*surf.gii"))
    has_anat = any(root.glob("sub-*/**/anat/*desc-preproc_T1w.nii.gz"))

    rows, issues = [], collections.Counter()
    for i, ((fdir, key), spaces) in enumerate(runs.items()):
        target = spaces.get(TARGET)
        conv = next((spaces[s] for s in spaces if s[0] == CONVERTIBLE), None)
        use = target or conv or next(iter(spaces.values()))
        prefix = use.name.split("_space-")[0] if "_space-" in use.name else use.name.split("_desc-preproc_bold")[0]
        conf = fdir / f"{prefix}_desc-confounds_timeseries.tsv"
        conf_old = fdir / f"{prefix}_desc-confounds_regressors.tsv"
        conf_use = conf if conf.exists() else (conf_old if conf_old.exists() else None)
        mask = Path(str(use).replace("_desc-preproc_bold.nii.gz", "_desc-brain_mask.nii.gz"))
        action = "step2" if target else ("step7" if conv else "rerun")
        r = dict(run=key, folder=str(fdir.relative_to(root)), spaces=";".join(f"{s}:{res}" for s, res in spaces),
                 action=action, confounds=("current" if conf_use == conf else "old-name" if conf_use else "MISSING"),
                 brain_mask="yes" if mask.exists() else "no", tr_json="", tr_header="", volumes="", confound_rows="", problems="")
        probs = []
        if conf_use is None:
            probs.append("no_confounds")
        if not a.max_runs or i < a.max_runs:
            try:
                img = nib.load(str(use))
                trj, trh = tr_of(Path(str(use).replace(".nii.gz", ".json")), img)
                r.update(tr_json=trj if trj is not None else "", tr_header=round(trh, 4) if trh else "",
                         volumes=img.shape[3] if img.ndim == 4 else 1)
                if trj is None and not trh:
                    probs.append("no_tr")
                elif trj is not None and trh and abs(float(trj) - trh) > 1e-3:
                    probs.append("tr_header_differs_from_json")
                if conf_use is not None:
                    nr = n_rows(conf_use); r["confound_rows"] = nr
                    if img.ndim == 4 and nr != img.shape[3]:
                        probs.append("confound_rows_differ_from_volumes")
            except Exception as e:
                probs.append(f"unreadable:{type(e).__name__}")
        r["problems"] = ";".join(probs)
        for pr in probs:
            issues[pr.split(":")[0]] += 1
        rows.append(r)

    acts = collections.Counter(r["action"] for r in rows)
    blocking = {k: v for k, v in issues.items() if k in ("no_confounds", "confound_rows_differ_from_volumes", "no_tr", "unreadable")}
    if not rows:
        decision = "blocked"
        why = "no *_desc-preproc_bold.nii.gz" + (f" (CIFTI only: {n_cifti} dtseries)" if n_cifti else "") + \
              (f" (looks like --level minimal: {n_xfm} BOLD transforms, no preproc BOLD)" if n_xfm else "")
    elif blocking:
        decision, why = "blocked", f"problems {dict(blocking)}"
    elif len(acts) > 1:
        decision, why = "blocked", f"mixed spaces across runs {dict(acts)}: decide per subset"
    else:
        decision = next(iter(acts)); why = ""

    print(f"fMRIPrep folder : {root}")
    print(f"generated by    : {version}")
    print(f"BOLD runs       : {len(rows)} (subjects {len({r['folder'].split('/')[0] for r in rows})}); per-run action {dict(acts)}")
    print(f"spaces          : {dict(collections.Counter(s for r in rows for s in r['spaces'].split(';')))}")
    print(f"confounds       : {dict(collections.Counter(r['confounds'] for r in rows))}; brain mask {dict(collections.Counter(r['brain_mask'] for r in rows))}")
    print(f"anatomy         : preproc T1w {'yes' if has_anat else 'no'}, FreeSurfer {'yes' if has_fs else 'no'}" + (f"; notes {notes}" if notes else ""))
    if n_cifti:
        print(f"CIFTI           : {n_cifti} dtseries (not used by step 2)")
    if issues:
        print(f"problems        : {dict(issues)}")
    print(f"DECISION        : {decision}" + (f"  ({why})" if why else ""))
    if decision == "step2":
        print("next            : DATA_ROOT=<new study root> SRC_FMRIPREP=<this folder> bash tools/postprocess_fmriprep.sh")
    elif decision == "step7":
        print("next            : DATA_ROOT=<new study root> SRC_FMRIPREP=<this folder> bash tools/postprocess_fmriprep.sh "
              "(converts 2009c -> NLin6 first; FC deviation of the conversion is documented in docs/LESSONS.md section 8)")
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        with open(a.report, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["run"], delimiter="\t")
            w.writeheader(); w.writerows(rows)
        print(f"report          : {a.report}")
    sys.exit({"step2": 0, "step7": 0, "rerun": 2}.get(decision, 3))


if __name__ == "__main__":
    main()

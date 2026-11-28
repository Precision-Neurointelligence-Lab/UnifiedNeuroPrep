#!/usr/bin/env python3
"""Inventory existing derivatives session by session and say what is still missing (check first, process only what
is missing). Reads directory listings and file names only: no image data, no tarballs. Standard library only.
Use it before a run when a dataset arrives with some results already made (by you, a collaborator or a data release).

usage: check_dataset.py [--raw-bids DIR] [--fmriprep DIR] [--fmriprep-tars DIR] [--freesurfer DIR]
                        [--roi-dir DIR] [--t1-dir DIR] [--feature-table CSV] [--roi-atlases "A B ..."]
                        [--fs-atlases "aparc ..."] [--out TSV]
  --raw-bids       raw BIDS root: sub-*/[ses-*/]anat/*_T1w.nii.gz and func/*_bold.nii.gz
  --fmriprep       fMRIPrep derivatives: sub-*/[ses-*/]func/*_desc-preproc_bold.nii.gz (+ *_desc-confounds_timeseries.tsv),
                   sub-*/[ses-*/]anat/*_desc-preproc_T1w.nii.gz, sourcedata/freesurfer/sub-*/ (one run per subject),
                   sub-X_ses-Y.html (one fMRIPrep run per session)
  --fmriprep-tars  per-session tarballs sub-X_ses-Y.tar.gz of whole fMRIPrep outputs (as some collaborators deliver
                   them). Counted as fMRIPrep anat + FreeSurfer done; not opened (check one with tar -tzf).
                   Tars from --anat-only runs have no BOLD inside.
  --freesurfer     per-session FreeSurfer dirs sub-X_ses-Y/ with stats/ or fs_*.stats, or a SUBJECTS_DIR with
                   sub-X/ (one FreeSurfer per subject: all visits averaged, flagged)
  --roi-dir        ROI outputs <Atlas>/<run>_roi_ts_<Atlas>.csv and <run>_fc_<Atlas>.csv, directly below the folder
                   or one level down in sub-*/ (UnifiedNeuroPrep: <output>/fmri/connectivity)
  --t1-dir         exported skull-stripped T1: <tag>_desc-brain_T1w.nii.gz (or <tag>_desc-brainmask_T1w.nii.gz)
  --feature-table  existing per-session FreeSurfer feature table(s), comma-separated; a session counts as covered when
                   a row has session_dir == tag, or bids_sub/bids_ses, sub/ses or subject_id/time_id equal to it
Writes one row per session (TSV) and prints a summary of the actions. Actions:
  action_fmriprep : run fMRIPrep with BOLD | run fMRIPrep --anat-only | rerun fMRIPrep with recon-all | skip
  action_fmri     : skip (all ROI atlases) | extract ROI/FC | wrong output space | after fMRIPrep | none (no BOLD)
  action_t1       : skip | export brain.mgz | after fMRIPrep | none (no T1w)
  action_features : skip | tables from FreeSurfer stats [+ annot_stats for <atlas>] | after fMRIPrep | none (no T1w)
"""
import argparse
import csv
import os
import re
import sys
from collections import defaultdict

# the 13 atlases bundled with UnifiedNeuroPrep (names used in its FC outputs)
DEFAULT_ATLASES = ["Schaefer100PlusSubcort35", "Schaefer100PlusSubcortTian16", "Schaefer100PlusSubcortTian32",
                   "Schaefer100PlusSubcortTian50", "Schaefer100PlusSubcortTian54", "Schaefer200", "Schaefer300",
                   "Schaefer400", "Gordon333", "Shen268", "AAL116", "AAL3v1", "Power264"]
RECON_ALL_ATLASES = ["aparc", "aparc.a2009s", "aparc.DKTatlas", "aparc.pial", "BA_exvivo", "BA_exvivo.thresh"]
SUBSES = re.compile(r"sub-([A-Za-z0-9]+)(?:_ses-([A-Za-z0-9]+))?")


def ls(d):
    try:
        return sorted(e.name for e in os.scandir(d))
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return []


def isdir(p):
    return os.path.isdir(p)


def tag(sub, ses):
    return f"sub-{sub}_ses-{ses}" if ses else f"sub-{sub}"


def session_dirs(root):
    """yield (sub, ses, path) for sub-*/ses-* or sub-* (no sessions) under a BIDS-like root"""
    for s in ls(root):
        if not s.startswith("sub-") or not isdir(os.path.join(root, s)):
            continue
        sub = s[4:]
        sess = [x for x in ls(os.path.join(root, s)) if x.startswith("ses-") and isdir(os.path.join(root, s, x))]
        if sess:
            for x in sess:
                yield sub, x[4:], os.path.join(root, s, x)
        else:
            yield sub, "", os.path.join(root, s)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for o in ("raw-bids", "fmriprep", "fmriprep-tars", "freesurfer", "roi-dir", "t1-dir", "feature-table", "out"):
        ap.add_argument(f"--{o}")
    ap.add_argument("--roi-atlases", default=" ".join(DEFAULT_ATLASES))
    ap.add_argument("--fs-atlases", default="aparc aparc.a2009s aparc.DKTatlas BA_exvivo",
                    help="surface atlases wanted in the feature tables; ones recon-all does not make (e.g. "
                         "Schaefer2018_100Parcels_7Networks_order) are produced by annot_stats.sh")
    a = ap.parse_args()
    roi_atlases = a.roi_atlases.split()
    fs_atlases = a.fs_atlases.split()
    S = defaultdict(lambda: defaultdict(lambda: 0))   # tag -> field -> value
    keys = {}

    def rec(sub, ses):
        t = tag(sub, ses)
        keys[t] = (sub, ses)
        return S[t]

    # raw BIDS
    if a.raw_bids:
        for sub, ses, p in session_dirs(a.raw_bids):
            r = rec(sub, ses)
            r["has_T1w"] = int(any(f.endswith("_T1w.nii.gz") or f.endswith("_T1w.nii") for f in ls(os.path.join(p, "anat"))))
            r["n_bold"] = sum(f.endswith("_bold.nii.gz") or f.endswith("_bold.nii") for f in ls(os.path.join(p, "func")))
    # fMRIPrep derivatives
    fs_subject_level = set()
    if a.fmriprep:
        for sub, ses, p in session_dirs(a.fmriprep):
            r = rec(sub, ses)
            func = ls(os.path.join(p, "func"))
            conf = {f.split("_desc-confounds")[0] for f in func if f.endswith("_desc-confounds_timeseries.tsv")}
            for f in func:
                if not f.endswith("_desc-preproc_bold.nii.gz"):
                    continue
                base = f.split("_space-")[0]
                if "_space-MNI152NLin6Asym_res-2_" in f:
                    r["fmriprep_func_mni6"] += int(base in conf)
                    r["func_without_confounds"] += int(base not in conf)
                else:
                    r["fmriprep_func_other"] += 1
            anat = ls(os.path.join(p, "anat"))
            r["fmriprep_anat"] = int(any(f.endswith("_desc-preproc_T1w.nii.gz") and "_space-" not in f for f in anat))
        for f in ls(a.fmriprep):
            m = re.fullmatch(r"sub-([A-Za-z0-9]+)_ses-([A-Za-z0-9]+)\.html", f)
            if m:
                rec(m.group(1), m.group(2))["fmriprep_session_done"] = 1
        fsd = os.path.join(a.fmriprep, "sourcedata", "freesurfer")
        for s in ls(fsd):
            if s.startswith("sub-") and os.path.exists(os.path.join(fsd, s, "scripts", "recon-all.done")):
                fs_subject_level.add(s[4:])
    # per-session tarballs
    if a.fmriprep_tars:
        for f in ls(a.fmriprep_tars):
            m = re.fullmatch(r"sub-([A-Za-z0-9]+)_ses-([A-Za-z0-9]+)\.tar\.gz", f)
            if m:
                r = rec(m.group(1), m.group(2))
                r["fmriprep_tar"] = 1
    # FreeSurfer dirs
    if a.freesurfer:
        for d in ls(a.freesurfer):
            p = os.path.join(a.freesurfer, d)
            m = SUBSES.fullmatch(d)
            if not m or not isdir(p):
                continue
            files = ls(os.path.join(p, "stats")) or [f[3:] for f in ls(p) if f.startswith("fs_") and f.endswith(".stats")]
            if not m.group(2):
                if os.path.exists(os.path.join(p, "scripts", "recon-all.done")) or files:
                    fs_subject_level.add(m.group(1))
                continue
            r = rec(m.group(1), m.group(2))
            if files:
                r["freesurfer"] = 1
                surf = sorted({f[3:-6] for f in files if f.startswith("lh.") and f.endswith(".stats") and f"rh.{f[3:]}" in files})
                r["fs_stats_atlases"] = " ".join(x for x in surf if x not in ("curv", "w-g.pct"))
                r["has_aseg_stats"] = int("aseg.stats" in files)
    # ROI outputs
    if a.roi_dir:
        # <roi_dir>/<Atlas>/ (flat) or <roi_dir>/sub-*/<Atlas>/ (UnifiedNeuroPrep <output>/fmri/connectivity)
        bases = [a.roi_dir] + [os.path.join(a.roi_dir, d) for d in ls(a.roi_dir) if d.startswith("sub-")]
        for atlas in roi_atlases:
            files = set()
            for base in bases:
                files |= set(ls(os.path.join(base, atlas)))
            for f in files:
                suf = f"_roi_ts_{atlas}.csv"
                if not f.endswith(suf):
                    continue
                run = f[: -len(suf)]
                m = SUBSES.match(run)
                if m and f"{run}_fc_{atlas}.csv" in files:
                    r = rec(m.group(1), m.group(2) or "")
                    r.setdefault("_roi_runs", defaultdict(set))
                    r["_roi_runs"][atlas].add(run)
    # exported T1
    if a.t1_dir:
        for f in ls(a.t1_dir):
            m = re.fullmatch(r"(sub-[A-Za-z0-9]+(?:_ses-[A-Za-z0-9]+)?)_desc-(brain|brainmask)_T1w\.nii\.gz", f)
            if m:
                mm = SUBSES.fullmatch(m.group(1))
                rec(mm.group(1), mm.group(2) or "")[f"t1_export_{m.group(2)}"] = 1
    # existing feature tables
    covered = set()
    if a.feature_table:
        for path in a.feature_table.split(","):
            with open(path, newline="") as fh:
                for row in csv.DictReader(fh):
                    for sk, tk in (("session_dir", None), ("bids_sub", "bids_ses"), ("sub", "ses"), ("subject_id", "time_id")):
                        if sk in row and (tk is None or tk in row):
                            covered.add(row[sk] if tk is None else tag(row[sk], row[tk]))

    rows = []
    for t in sorted(S):
        r = S[t]
        sub, ses = keys[t]
        fs = bool(r["freesurfer"] or r["fmriprep_tar"])
        fs_subj = sub in fs_subject_level and not fs
        anat = bool(r["fmriprep_anat"] or r["fmriprep_tar"] or r["fmriprep_session_done"])
        roi_runs = r.get("_roi_runs", {})
        runs_all = set().union(*roi_runs.values()) if roi_runs else set()
        complete = [x for x in roi_atlases if runs_all and roi_runs.get(x, set()) >= runs_all]
        n_mni6 = r["fmriprep_func_mni6"]
        # actions
        if r["n_bold"] and not n_mni6 and not runs_all:
            act_prep = "run fMRIPrep with BOLD"
        elif r["has_T1w"] and not fs and not anat:
            act_prep = "run fMRIPrep --anat-only"
        elif anat and not fs and not fs_subj:
            act_prep = "rerun fMRIPrep with recon-all"
        else:
            act_prep = "skip"
        if runs_all and len(complete) == len(roi_atlases) and (not n_mni6 or len(runs_all) >= n_mni6):
            act_fmri = "skip (all ROI atlases)"
        elif n_mni6:
            act_fmri = "extract ROI/FC" + (f" (missing {len(roi_atlases) - len(complete)} atlases)" if runs_all else "")
        elif r["fmriprep_func_other"]:
            act_fmri = "wrong output space: rerun fMRIPrep with MNI152NLin6Asym:res-2"
        elif r["n_bold"]:
            act_fmri = "after fMRIPrep"
        elif runs_all:
            act_fmri = f"partial ROI ({len(complete)}/{len(roi_atlases)} atlases), no fMRIPrep BOLD found"
        else:
            act_fmri = "none (no BOLD)"
        if r["t1_export_brain"]:
            act_t1 = "skip"
        elif fs:
            act_t1 = "export brain.mgz"
        elif fs_subj:
            act_t1 = "subject-level FreeSurfer only (all visits averaged): rerun per session"
        elif r["has_T1w"] or anat:
            act_t1 = "after fMRIPrep"
        else:
            act_t1 = "none (no T1w)"
        have = set((r["fs_stats_atlases"] or "").split()) if r["fs_stats_atlases"] else (set(RECON_ALL_ATLASES) if r["fmriprep_tar"] else set())
        if t in covered:
            act_feat = "skip"
        elif fs:
            todo = [x for x in fs_atlases if x not in have]
            in_tar = [x for x in todo if x in RECON_ALL_ATLASES and r["fmriprep_tar"]]
            custom = [x for x in todo if x not in in_tar]
            act_feat = ("tables from FreeSurfer stats" + (f" + extract from tar for {' '.join(in_tar)}" if in_tar else "")
                        + (f" + annot_stats for {' '.join(custom)}" if custom else ""))
        elif r["has_T1w"] or anat:
            act_feat = "after fMRIPrep"
        else:
            act_feat = "none (no T1w)"
        rows.append(dict(session=t, sub=sub, ses=ses, has_T1w=r["has_T1w"], n_bold=r["n_bold"],
                         fmriprep_func_mni6=n_mni6, fmriprep_func_other=r["fmriprep_func_other"],
                         func_without_confounds=r["func_without_confounds"], fmriprep_anat=int(anat),
                         fmriprep_tar=r["fmriprep_tar"], freesurfer=int(fs), freesurfer_subject_level=int(fs_subj),
                         fs_stats_atlases=r["fs_stats_atlases"] or ("(in tar)" if r["fmriprep_tar"] else ""),
                         roi_runs=len(runs_all), roi_atlases_complete=len(complete),
                         t1_export_brain=r["t1_export_brain"], t1_export_brainmask=r["t1_export_brainmask"],
                         action_fmriprep=act_prep, action_fmri=act_fmri, action_t1=act_t1, action_features=act_feat))
    if a.out:
        with open(a.out, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["session"], delimiter="\t")
            w.writeheader()
            w.writerows(rows)
    print(f"sessions: {len(rows)}  subjects: {len({r['sub'] for r in rows})}")
    for col in ("action_fmriprep", "action_fmri", "action_t1", "action_features"):
        cnt = defaultdict(int)
        for r in rows:
            cnt[re.sub(r" for [^+]+", " for <atlases> ", r[col]).strip()] += 1
        print(f"{col}: " + "; ".join(f"{k}: {v}" for k, v in sorted(cnt.items(), key=lambda kv: -kv[1])))
    if fs_subject_level:
        print(f"note: {len(fs_subject_level)} subjects have one FreeSurfer per subject (visits averaged), not per session")
    if a.out:
        print(f"-> {a.out}")


if __name__ == "__main__":
    sys.exit(main())

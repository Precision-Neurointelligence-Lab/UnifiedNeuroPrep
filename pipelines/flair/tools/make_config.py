#!/usr/bin/env python3
"""Sessions config of the FLAIR / WMH pipeline from a raw BIDS folder: one row per session with a T1w and a FLAIR.

  make_config.py <BIDS_DIR> <DATA_ROOT> <CONFIG> [--fs-dir <SUBJECTS_DIR>] [--overrides <tsv>] [--ses-label 01]

Reads file names only, plus the NIfTI header of a session's candidates when it has several T1w or FLAIR images.
Writes:
  <CONFIG>                                  sub, ses, t1, flair, fs_dir, base   (lib/common.sh read_row)
  <DATA_ROOT>/config/<DS>_input_selection.tsv
                                            every session of the BIDS folder: candidates, the chosen images and why,
                                            the FreeSurfer reused, or why the session has no row
Session folders: sub-X/ses-Y/anat/. A BIDS folder without ses- level gets ses-<--ses-label> (no files are moved).
Choice when a session has several candidates (the original pipeline stopped there; this one decides and records it,
lab rule: process everything usable, flag it in the known issues):
  1. an explicit choice in --overrides (columns sub, ses, t1_filename, flair_filename; file names only; default
     <DATA_ROOT>/config/input_overrides.tsv) wins;
  2. otherwise the image with the smallest voxel volume (highest resolution), then the larger field of view (voxels),
     then the first name. 4D images and images whose header cannot be read are never chosen.
Existing FreeSurfer (--fs-dir): <fs-dir>/sub-X_ses-Y, else <fs-dir>/sub-X when the subject has only this session.
It is used only when complete (the files step 3 and the bullseye parcellation read); otherwise recon-all runs.
The FreeSurfer must come from the same T1w: the pipeline cannot check this, the person who sets --fs-dir does.
"""
import argparse
import csv
import os
import re
import sys
from pathlib import Path

FS_REQUIRED = ["mri/wmparc.mgz", "mri/aseg.mgz", "mri/ribbon.mgz", "label/lh.aparc.annot", "label/rh.aparc.annot",
               "surf/lh.white", "surf/rh.white", "surf/lh.pial", "surf/rh.pial"]
NII = re.compile(r"\.nii(\.gz)?$")


def header_info(p):
    """(voxel volume mm3, number of voxels, ndim) or None when unreadable."""
    try:
        import nibabel as nib
        h = nib.load(str(p)).header
        shp = h.get_data_shape()
        z = h.get_zooms()[:3]
        nd = len([s for s in shp if s > 1])
        return float(z[0] * z[1] * z[2]), int(shp[0] * shp[1] * shp[2]), nd
    except Exception:
        return None


def choose(cands, override):
    """(chosen path or None, rule text)."""
    if override:
        hit = [c for c in cands if c.name == override]
        if hit:
            return hit[0], "override"
        return None, f"override {override} is not a candidate"
    if len(cands) == 1:
        return cands[0], "single"
    info = []
    for c in cands:
        h = header_info(c)
        if h is None or h[2] > 3:
            continue
        info.append((h[0], -h[1], c.name, c))
    if not info:
        return None, "no readable 3D candidate"
    info.sort()
    return info[0][3], f"auto: highest resolution of {len(cands)} ({info[0][0]:.2f} mm3 voxels)"


def fs_complete(d):
    return d.is_dir() and all((d / r).is_file() and (d / r).stat().st_size > 0 for r in FS_REQUIRED)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bids")
    ap.add_argument("data_root")
    ap.add_argument("config")
    ap.add_argument("--fs-dir", default="")
    ap.add_argument("--overrides", default="")
    ap.add_argument("--ses-label", default="01")
    a = ap.parse_args()
    bids, root, conf = Path(a.bids).resolve(), Path(a.data_root), Path(a.config)
    ds = re.sub(r"_sessions\.tsv$", "", conf.name)
    ovp = Path(a.overrides) if a.overrides else root / "config" / "input_overrides.tsv"
    ov = {}
    if ovp.is_file():
        for r in csv.DictReader(open(ovp), delimiter="\t"):
            ov[(r["sub"].replace("sub-", ""), r["ses"].replace("ses-", ""))] = (r.get("t1_filename", ""), r.get("flair_filename", ""))
    sessions = []   # (sub, ses, anat dir)
    for sd in sorted(bids.glob("sub-*")):
        if not sd.is_dir():
            continue
        sub = sd.name[4:]
        ses_dirs = sorted(x for x in sd.glob("ses-*") if x.is_dir())
        if ses_dirs:
            sessions += [(sub, x.name[4:], x / "anat") for x in ses_dirs]
        elif (sd / "anat").is_dir():
            sessions.append((sub, a.ses_label, sd / "anat"))
    n_ses = {}
    for sub, _, _ in sessions:
        n_ses[sub] = n_ses.get(sub, 0) + 1
    fsd = Path(a.fs_dir) if a.fs_dir else None
    rows, sel = [], []
    for sub, ses, anat in sessions:
        files = sorted(p for p in anat.glob("*") if NII.search(p.name)) if anat.is_dir() else []
        t1c = [p for p in files if NII.sub("", p.name).endswith("_T1w")]
        flc = [p for p in files if NII.sub("", p.name).endswith("_FLAIR")]
        o = ov.get((sub, ses), ("", ""))
        t1, t1r = choose(t1c, o[0]) if t1c else (None, "no T1w")
        fl, flr = choose(flc, o[1]) if flc else (None, "no FLAIR")
        fs, fsr = "", "recon-all (no --fs-dir)" if not fsd else "recon-all (no complete FreeSurfer found)"
        if fsd:
            for cand, why in ((fsd / f"sub-{sub}_ses-{ses}", "session folder"),
                              (fsd / f"sub-{sub}", "subject folder (single session)")):
                if cand.name == f"sub-{sub}" and n_ses[sub] > 1:
                    if cand.exists():
                        fsr = "recon-all (subject folder exists but the subject has several sessions)"
                    continue
                if fs_complete(cand):
                    fs, fsr = str(cand.resolve()), f"reuse: {why}"
                    break
                if cand.exists():
                    fsr = f"recon-all ({cand.name} incomplete)"
        ok = t1 is not None and fl is not None
        base = root / "sessions" / f"sub-{sub}_ses-{ses}"
        sel.append([sub, ses, len(t1c), len(flc), t1.name if t1 else "", t1r, fl.name if fl else "", flr,
                    fs, fsr, "row" if ok else "no row"])
        if ok:
            rows.append([sub, ses, str(t1), str(fl), fs or "-", str(base)])
    conf.parent.mkdir(parents=True, exist_ok=True)
    tmp = conf.with_name(conf.name + ".tmp")
    with open(tmp, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["sub", "ses", "t1", "flair", "fs_dir", "base"])
        w.writerows(rows)
    os.replace(tmp, conf)
    sp = conf.parent / f"{ds}_input_selection.tsv"
    with open(sp, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["sub", "ses", "n_t1w", "n_flair", "t1w", "t1w_rule", "flair", "flair_rule", "fs_dir", "fs_rule", "result"])
        w.writerows(sel)
    multi = sum(1 for s in sel if s[2] > 1 or s[3] > 1)
    reuse = sum(1 for s in sel if s[8])
    print(f"{ds}: {len(sessions)} sessions in {bids}; {len(rows)} with T1w + FLAIR -> {conf} "
          f"({multi} with several candidates, chosen as recorded; FreeSurfer reused for {reuse}); details: {sp}")
    return 0 if rows else 1


if __name__ == "__main__":
    sys.exit(main())

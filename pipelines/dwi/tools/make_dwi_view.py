#!/usr/bin/env python3
"""Build a BIDS view for the DWI pipeline from a raw BIDS tree (added 2026-11-02): symbolic links to the raw T1w and
DWI images, copies of the small files (bval, bvec, JSON), nothing is modified in the raw data.
usage: make_dwi_view.py <raw_bids> <view> [--exclude sessions.txt] [--dwi-json '{"PhaseEncodingDirection": "j-", ...}']
  --exclude      lines "<sub> <ses> [reason]" (without sub-/ses-): sessions left out, e.g. truncated files at the source
  --dwi-json     metadata for releases without DWI sidecars: written as the sidecar of every DWI run that has no own
                 JSON (and as a dataset-level dwi.json for reference). Per-run files are required: QSIPrep 1.1.1 reads
                 the DWI's own sidecar when it gathers the eddy/topup inputs (no BIDS inheritance) and stops with
                 "No corresponding json file found" (ExampleStudy 2026-11-02). Write down where the values come from
                 (key "Comment"): they reach eddy, and wrong values are not detected later.
Only sessions with both a T1w and a DWI series are linked; field maps are linked too (IntendedFor paths stay valid
because the folder layout is unchanged). Existing links and sidecars are kept, so the command can be run again after a download.
"""
import argparse
import json
import os
import shutil
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("raw", type=Path)
    ap.add_argument("view", type=Path)
    ap.add_argument("--exclude", type=Path)
    ap.add_argument("--dwi-json", default="")
    a = ap.parse_args()
    excl = set()
    if a.exclude and a.exclude.exists():
        for l in open(a.exclude):
            p = l.split()
            if len(p) >= 2 and not l.startswith("#"):
                excl.add((p[0].replace("sub-", ""), p[1].replace("ses-", "")))
    a.view.mkdir(parents=True, exist_ok=True)
    for f in ("dataset_description.json", "participants.tsv", "participants.json"):
        if (a.raw / f).exists() and not (a.view / f).exists():
            shutil.copyfile(a.raw / f, a.view / f)
    if a.dwi_json:
        (a.view / "dwi.json").write_text(json.dumps(json.loads(a.dwi_json), indent=2) + "\n")
    n = skipped = sidecars = 0
    for sd in sorted(a.raw.glob("sub-*/ses-*")):
        sub, ses = sd.parent.name[4:], sd.name[4:]
        if (sub, ses) in excl:
            skipped += 1
            continue
        if not (list((sd / "anat").glob("*_T1w.nii*")) and list((sd / "dwi").glob("*_dwi.nii*"))):
            continue
        for kind, pats in (("anat", ["*_T1w.*"]), ("dwi", ["*_dwi.*"]), ("fmap", ["*"])):
            for f in sorted(p for pat in pats for p in (sd / kind).glob(pat)):
                dst = a.view / f"sub-{sub}" / f"ses-{ses}" / kind / f.name
                if dst.exists() or dst.is_symlink():
                    continue
                dst.parent.mkdir(parents=True, exist_ok=True)
                if f.name.endswith((".nii", ".nii.gz")):
                    os.symlink(f.resolve(), dst)
                else:
                    shutil.copyfile(f, dst)
        if a.dwi_json:
            for nii in sorted((a.view / f"sub-{sub}" / f"ses-{ses}" / "dwi").glob("*_dwi.nii*")):
                side = nii.parent / (nii.name.split(".nii")[0] + ".json")
                if not side.exists():
                    side.write_text(json.dumps(json.loads(a.dwi_json), indent=2) + "\n")
                    sidecars += 1
        n += 1
    print(f"{n} sessions linked into {a.view} ({skipped} excluded)" + (f", dataset-level dwi.json + {sidecars} new per-run sidecars written" if a.dwi_json else ""))


if __name__ == "__main__":
    main()

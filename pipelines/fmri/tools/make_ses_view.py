#!/usr/bin/env python3
"""
BIDS view of a single-visit dataset (no ses- level) with every subject's visit labelled ses-<LABEL>, as the per-session
pipeline expects (sub-X_ses-Y). Image files are HARD LINKS to the raw download (same inode, no extra space, raw files
never modified); JSON sidecars whose content must change are written as new files; top-level files are copied.

Why the JSON rewrite: a field-map sidecar's IntendedFor names the BOLD file relative to the subject folder
("func/sub-001_task-rest_bold.nii.gz"). After the renaming to ses-01 that path no longer exists, fMRIPrep cannot link
the field map to the BOLD and silently skips distortion correction (SUDMEX-CONN 2026-11-01: 140 sessions without
SDC). So every IntendedFor entry is rewritten to the view's name ("ses-01/func/sub-001_ses-01_task-rest_bold.nii.gz";
bids:: URIs likewise). B0FieldIdentifier / B0FieldSource need no change.

usage: make_ses_view.py <RAW_BIDS> <VIEW_DIR> [--label 01] [--modalities anat func fmap]     build or update a view
       make_ses_view.py <RAW_BIDS> <VIEW_DIR> --fix-intendedfor                              repair an existing view
Idempotent. Afterwards run tools/check_raw_bids.py on the view (fmap_not_linked must be 0).
"""
import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path


def view_name(sub, label, raw_name):
    rest = raw_name[len(sub) + 1:] if raw_name.startswith(sub + "_") else raw_name
    return f"{sub}_ses-{label}_{rest}"


def rewrite_intendedfor(entries, sub, label):
    out = []
    for x in entries:
        uri = x.startswith("bids::")
        p = x[len("bids::"):] if uri else x
        parts = p.split("/")
        if uri and parts and parts[0] == sub:          # bids::sub-X/func/file -> bids::sub-X/ses-L/func/file
            parts = parts[1:]
            prefix = f"bids::{sub}/ses-{label}/"
        else:                                            # func/file (relative to the subject folder)
            prefix = f"ses-{label}/"
        if len(parts) >= 1 and not parts[0].startswith("ses-"):
            parts[-1] = view_name(sub, label, parts[-1])
            out.append(prefix + "/".join(parts))
        else:
            out.append(x)                                # already has a session level: leave it
    return out


def write_json(dst, data):
    tmp = dst.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    if dst.exists() or dst.is_symlink():
        dst.unlink()                                     # breaks the hard link; the raw file stays untouched
    os.replace(tmp, dst)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("raw", type=Path); ap.add_argument("view", type=Path)
    ap.add_argument("--label", default="01")
    ap.add_argument("--modalities", nargs="*", default=["anat", "func", "fmap"])
    ap.add_argument("--fix-intendedfor", action="store_true", help="only rewrite the IntendedFor entries of an existing view")
    a = ap.parse_args()
    raw, view, label = a.raw.resolve(), a.view, a.label
    n_link = n_json = 0
    if not a.fix_intendedfor:
        view.mkdir(parents=True, exist_ok=True)
        for f in sorted(raw.iterdir()):
            if f.is_file() and not (view / f.name).exists():
                shutil.copy2(f, view / f.name)
    for sdir in sorted(p for p in (raw if not a.fix_intendedfor else view).glob("sub-*") if p.is_dir()):
        sub = sdir.name
        for mod in a.modalities:
            src_dir = (raw / sub / mod) if not a.fix_intendedfor else (view / sub / f"ses-{label}" / mod)
            if not src_dir.is_dir():
                continue
            dst_dir = view / sub / f"ses-{label}" / mod
            dst_dir.mkdir(parents=True, exist_ok=True)
            for f in sorted(src_dir.iterdir()):
                if not f.is_file() or f.name.startswith("."):
                    continue
                dst = dst_dir / (view_name(sub, label, f.name) if not a.fix_intendedfor else f.name)
                if mod == "fmap" and f.name.endswith(".json"):
                    d = json.loads(f.read_text())
                    it = d.get("IntendedFor")
                    if it:
                        new = rewrite_intendedfor([it] if isinstance(it, str) else list(it), sub, label)
                        d["IntendedFor"] = new[0] if isinstance(it, str) else new
                        if a.fix_intendedfor or not dst.exists() or json.loads(dst.read_text()) != d:
                            write_json(dst, d); n_json += 1
                        continue
                if a.fix_intendedfor:
                    continue
                if not dst.exists():
                    os.link(f, dst); n_link += 1
    if not a.fix_intendedfor:
        (view / "README_view.txt").write_text(
            f"BIDS view of {raw} with the single visit of every subject labelled ses-{label} (added by us, not part of the\n"
            f"release). Image files are hard links to the raw download; field-map JSON sidecars are copies with IntendedFor\n"
            f"rewritten to the view's file names. Built by tools/make_ses_view.py.\n")
    print(f"{view}: {n_link} new hard links, {n_json} field-map JSONs written with rewritten IntendedFor; "
          f"subjects in view: {len(list(view.glob('sub-*')))}")
    print("next: python3 tools/check_raw_bids.py", view, " (fmap_not_linked must be 0)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Seed a session's SUBJECTS_DIR with an existing FreeSurfer run so that fMRIPrep skips recon-all (REUSE_FS in
01_fmriprep/fmriprep_array.sbatch). Use it when only the functional part has to be redone: a field map that was not
linked, a changed output space, an added task. recon-all is the bulk of a session (6-8 h of ~8-10 h).

ONLY a FreeSurfer that provably belongs to THIS session's own T1w is accepted. An older run of another pipeline may
have built its anatomical reference by averaging the subject's T1w across sessions (lab ExampleStudy, fMRIPrep 23.1.4); its
surfaces do not belong to one session, and reusing them would silently change the anatomy (user 2026-11-01). So every
one of these must hold, otherwise nothing is written and recon-all runs normally (exit 10):
  1. the source holds sourcedata/freesurfer/<subject> with scripts/recon-all.done and a log ending
     "finished without error"
  2. scripts/build-stamp.txt names the same FreeSurfer version as the fMRIPrep image (--fs-version)
  3. the 19 stats files of a complete run are present
  4. every input volume of recon-all (-i / mri_convert into mri/orig) carries this session's _ses-<ses>_ entity, and
     their number equals the session's raw T1w count: no cross-session average, no other session's image
  5. mri/rawavg.mgz has the shape and voxel size of the session's raw T1w

usage: reuse_freesurfer.py --tag sub-X_ses-Y --bids BIDS --dest <SUBJECTS_DIR> --source <dir of tars or dirs>
                           --fs-version 7.3.2 [--dry-run]
exit 0 reused (or already there), 10 not reused (reason printed), 1 error.
"""
import argparse
import os
import re
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

FS_STATS = ["aseg", "wmparc", "brainvol"] + [f"{h}.{s}" for h in ("lh", "rh") for s in
            ("aparc", "aparc.a2009s", "aparc.DKTatlas", "aparc.pial", "BA_exvivo", "BA_exvivo.thresh", "w-g.pct", "curv")]
KEEP = re.compile(r"/(mri|surf|label|stats|scripts|touch)/")


def no(msg):
    print(f"not reused: {msg}")
    sys.exit(10)


def find_source(source, tag):
    s = Path(source)
    for cand in (s / f"{tag}.tar.gz", s / f"{tag}.tar", s / tag):
        if cand.exists():
            return cand
    if s.is_file() and tag in s.name:
        return s
    return None


def members_of(src, sub):
    """(open handle or None, list of names, prefix of the subject dir)."""
    want = f"/sourcedata/freesurfer/sub-{sub}/"
    if src.is_dir():
        names = [str(p.relative_to(src)) for p in src.rglob("*") if p.is_file()]
        hits = [n for n in names if want[1:] in n or n.startswith(want[1:])]
        return None, names, hits
    t = tarfile.open(src, "r:gz" if src.name.endswith(".gz") else "r:")
    names = t.getnames()
    hits = [n for n in names if want in f"/{n}"]
    return t, names, hits


def read_text(t, src, name):
    if t is None:
        return (src / name).read_text(errors="replace")
    f = t.extractfile(name)
    return f.read().decode(errors="replace") if f else ""


def merged_session_template(t, src, names, text, base, raw_t1, ses):
    """2026-11-15: a session with several raw T1w gives recon-all ONE input, fMRIPrep's anat_merge template of them
    (anat_template_wf/anat_merge/<first T1w>_..._template.nii.gz). That is this session's own anatomy when the fMRIPrep
    run that made it selected T1w of this session only (fmriprep.toml [execution.bids_filters.t1w] session = <ses>);
    a cross-session average would have no such filter. Before, criterion 4 refused these sessions (ExampleStudy: 2 of 8
    reruns repeated recon-all, so their new fMRI no longer matched the delivered anatomy)."""
    if not (len(base) == 1 and len(raw_t1) > 1 and "_template" in base[0] and f"anat_merge/{base[0]}" in text):
        return False
    tomls = [n for n in names if n.endswith("/fmriprep.toml") and "/log/" in n]
    for n in tomls:
        m = re.search(r"\[execution\.bids_filters\.t1w\][^\[]*?session\s*=\s*\"([^\"]+)\"", read_text(t, src, n))
        if m and m.group(1) == ses:
            print(f"recon-all input is fMRIPrep's merged template of the session's {len(raw_t1)} T1w (filter session {ses}): accepted")
            return True
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for k in ("--tag", "--bids", "--dest", "--source"):
        ap.add_argument(k, required=True)
    ap.add_argument("--fs-version", default="")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    m = re.fullmatch(r"sub-([^_]+)_ses-(.+)", a.tag)
    if not m:
        no(f"tag {a.tag} is not sub-X_ses-Y")
    sub, ses = m.group(1), m.group(2)
    dest = Path(a.dest) / f"sub-{sub}"
    if (dest / "scripts" / "recon-all.done").exists():
        print(f"already present: {dest}")
        sys.exit(0)
    if dest.exists():
        no(f"{dest} exists but is not finished (a run in progress or a requeued task): recon-all resumes it")
    src = find_source(a.source, a.tag)
    if src is None:
        no(f"no source for {a.tag} under {a.source}")
    t, names, hits = members_of(src, sub)
    try:
        if not hits:
            no(f"{src} has no sourcedata/freesurfer/sub-{sub}")
        prefix = hits[0].split(f"sourcedata/freesurfer/sub-{sub}/")[0] + f"sourcedata/freesurfer/sub-{sub}/"
        have = {h[len(prefix):] for h in hits}
        if "scripts/recon-all.done" not in have:
            no("no scripts/recon-all.done")
        log = next((n for n in ("scripts/recon-all.log",) if n in have), None)
        if log is None or "finished without error" not in read_text(t, src, prefix + log)[-4000:]:
            no("recon-all.log does not end with 'finished without error'")
        missing = [s for s in FS_STATS if f"stats/{s}.stats" not in have]
        if missing:
            no(f"incomplete FreeSurfer, stats missing: {','.join(missing)}")
        if a.fs_version:
            stamp = read_text(t, src, prefix + "scripts/build-stamp.txt").strip() if "scripts/build-stamp.txt" in have else ""
            if a.fs_version not in stamp:
                no(f"FreeSurfer version differs: source '{stamp}', image '{a.fs_version}'")
        # 4. the recon-all inputs must be this session's own T1w (no cross-session average)
        text = read_text(t, src, prefix + "scripts/recon-all.log")[:400000]
        # one input per mri/orig/<NNN>.mgz slot; recon-all.log echoes each command line twice, so deduplicate by slot
        slots = {}
        for src_nii, slot in re.findall(r"mri_convert[^\n]*?(\S+\.nii(?:\.gz)?)[^\n]*?mri/orig/(\d+)\.mgz", text):
            slots[slot] = os.path.basename(src_nii)
        if not slots:
            for i, x in enumerate(dict.fromkeys(re.findall(r"recon-all[^\n]*?-i\s+(\S+)", text))):
                slots[f"{i:03d}"] = os.path.basename(x)
        if not slots:
            no("cannot read the recon-all input volumes from the log")
        base = [slots[k] for k in sorted(slots)]
        wrong = [x for x in base if f"_ses-{ses}_" not in x]
        if wrong:
            no(f"recon-all inputs do not belong to ses-{ses} (cross-session average?): {wrong[:3]}")
        raw_t1 = sorted(Path(a.bids).glob(f"sub-{sub}/ses-{ses}/anat/*_T1w.nii*"))
        if len(base) != len(raw_t1) and not merged_session_template(t, src, names, text, base, raw_t1, ses):
            no(f"recon-all used {len(base)} T1w, the session has {len(raw_t1)} raw T1w")
        # 5. same image
        if "mri/rawavg.mgz" in have and raw_t1:
            import nibabel as nib
            with tempfile.TemporaryDirectory(dir=os.environ.get("L_SCRATCH") or os.environ.get("TMPDIR") or "/tmp") as td:
                if t is None:
                    raw_path = src / (prefix + "mri/rawavg.mgz")
                else:
                    t.extract(prefix + "mri/rawavg.mgz", td, set_attrs=False, filter="data")
                    raw_path = Path(td) / prefix / "mri/rawavg.mgz"
                o, n = nib.load(str(raw_path)), nib.load(str(raw_t1[0]))
                if tuple(o.shape[:3]) != tuple(n.shape[:3]) or \
                   max(abs(x - y) for x, y in zip(o.header.get_zooms()[:3], n.header.get_zooms()[:3])) > 1e-3:
                    no(f"FreeSurfer input {o.shape[:3]} {o.header.get_zooms()[:3]} != raw T1w {n.shape[:3]} {n.header.get_zooms()[:3]}")
        if a.dry_run:
            print(f"would reuse {src} -> {dest} ({len(have)} files, inputs {base})")
            sys.exit(0)
        # write atomically: a half-extracted subject dir would make recon-all fail in a confusing way
        tmp = Path(str(dest) + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        if t is None:
            for rel in have:
                if KEEP.search(f"/{rel}"):
                    (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src / (prefix + rel), tmp / rel)
        else:
            for rel in have:   # TarFile.extractall has no set_attrs; extract member by member (bug seen 2026-11-02)
                if KEEP.search(f"/{rel}"):
                    t.extract(t.getmember(prefix + rel), tmp, set_attrs=False, filter="data")
            inner = tmp / prefix
            for p in inner.iterdir():
                shutil.move(str(p), tmp / p.name)
            shutil.rmtree(tmp / prefix.split("/")[0], ignore_errors=True)
        for s in ("scripts/IsRunning.lh+rh", "scripts/IsRunning.lh", "scripts/IsRunning.rh"):
            (tmp / s).unlink(missing_ok=True)
        os.replace(tmp, dest)
        print(f"reused FreeSurfer of {a.tag} from {src} -> {dest} (inputs {base})")
    finally:
        if t is not None:
            t.close()


if __name__ == "__main__":
    main()

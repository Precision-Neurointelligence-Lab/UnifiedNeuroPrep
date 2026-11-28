#!/usr/bin/env python3
"""Export one FreeSurfer volume per finished session (default brain.mgz) as NIfTI.

usage: export_fs_volume.py --data-root <DATA_ROOT> [--name brain] [--out-dir DIR] [--task-id i --n-tasks n]

Sessions = $DATA_ROOT/fmriprep/sub-X_ses-Y.html markers (per-session fMRIPrep layout of this pipeline).
Source, in order: $DATA_ROOT/freesurfer_min/<tag>/mri/<name>.mgz, else extracted from
$DATA_ROOT/fmriprep_ses_tars/<tag>.tar.gz (member <tag>/sourcedata/freesurfer/{sub-X_ses-Y|sub-X}/mri/<name>.mgz, ~30 s per
5 GB tar) into freesurfer_min. Output: <out-dir>/<tag>_desc-<name>_T1w.nii.gz (default out-dir
$DATA_ROOT/<name>_nii). Data, dtype and vox2ras affine are kept (FreeSurfer conformed 256^3 1 mm, LIA) and checked
by re-reading; writes go through a .part file. Existing outputs are skipped, so reruns only fill gaps.
--task-id/--n-tasks split the sorted session list for a Slurm array (task i takes every n-th session).

The lab's T1 image: brain.mgz = skull-stripped (fMRIPrep ANTs
mask) T1 after FreeSurfer's second, aseg-guided intensity normalisation.

Sessions without FreeSurfer (fMRIPrep run by somebody else without recon-all) are NOT exported by default: they are
listed in $DATA_ROOT/sessions_without_freesurfer.txt with a notice, because the preferred route is to run the
structural part again with FreeSurfer (step 1 with --anat-only, per session, T1w only, same image), which gives the
complete FreeSurfer features and the same anatomy as every other dataset. Sessions run without FreeSurfer on purpose
(listed in $DATA_ROOT/no_freesurfer_sessions.tsv by tools/no_freesurfer.sh) are counted as no_freesurfer and do not
make the job fail; any other session without FreeSurfer does (missing). Only if that is not wanted,
FALLBACK_FMRIPREP=1 builds a substitute T1 from fMRIPrep's desc-preproc_T1w and brain mask with FreeSurfer's conform +
first-pass normalisation (t1_from_fmriprep.py); it gives the MNI T1 and the ROI volumes of step 8, but no cortical
thickness / area / aseg features. Every exported T1 gets a <tag>_desc-<name>_T1w.json sidecar with "source":
"freesurfer_<name>.mgz" or "fmriprep_preproc_T1w", so later steps and the Box manifests know which sessions carry
the substitute.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import nibabel as nib
import numpy as np

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--data-root", type=Path, required=True)
ap.add_argument("--name", default="brain")
ap.add_argument("--out-dir", type=Path)
ap.add_argument("--task-id", type=int, default=int(os.environ.get("SLURM_ARRAY_TASK_ID", 0)))
ap.add_argument("--n-tasks", type=int, default=1)
ap.add_argument("--sessions", nargs="*", default=None, help="only these sub-X_ses-Y tags (post_session.sh exports the session it just finished)")
a = ap.parse_args()
root = a.data_root
fmriprep_dir = Path(os.environ.get("FMRIPREP_DIR", root / "fmriprep"))
fallback = os.environ.get("FALLBACK_FMRIPREP", "0") == "1" and a.name == "brain"
no_fs = []   # sessions without FreeSurfer (reported; exported only with FALLBACK_FMRIPREP=1)
if fallback:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import t1_from_fmriprep
    fp_img = os.environ.get("FMRIPREP_IMG", str(Path(os.environ["GROUP_HOME"]) / "fmriprep-25.1.3.simg"))
    fs_lic = os.environ.get("FS_LICENSE", str(Path(os.environ["GROUP_HOME"]) / "FreesurferLicense" / "freesurfer.txt"))
out_dir = a.out_dir or root / f"{a.name}_nii"
out_dir.mkdir(parents=True, exist_ok=True)
tags = sorted(p.name[:-5] for p in fmriprep_dir.glob("sub-*_ses-*.html"))[a.task_id::a.n_tasks]
if a.sessions:
    tags = [t for t in tags if t in set(a.sessions)]

# sessions run without FreeSurfer on purpose ($DATA_ROOT/no_freesurfer_sessions.tsv, tools/no_freesurfer.sh): without
# FALLBACK_FMRIPREP they are listed and counted, but do not make the job fail; any other session without FreeSurfer does
approved_no_fs = set()
_nf = Path(os.environ.get("NO_FS_LIST", str(root / "no_freesurfer_sessions.tsv")))
if _nf.exists():
    for line in _nf.read_text().splitlines():
        p = line.split()
        if len(p) >= 2:
            approved_no_fs.add((p[0].removeprefix("sub-"), p[1].removeprefix("ses-")))

stats = dict(converted=0, skipped=0, extracted=0, from_fmriprep=0, no_freesurfer=0, missing=0, mismatch=0)
for tag in tags:
    out = out_dir / f"{tag}_desc-{a.name}_T1w.nii.gz"
    if out.exists():
        stats["skipped"] += 1
        continue
    sub = tag.split("_ses-")[0]
    mri = root / "freesurfer_min" / tag / "mri"
    src = mri / f"{a.name}.mgz"
    if not src.exists():
        tar = root / "fmriprep_ses_tars" / f"{tag}.tar.gz"
        mri.mkdir(parents=True, exist_ok=True)
        # FreeSurfer subject dir sub-X_ses-Y (fMRIPrep >= 25.2 tracking sessions) or sub-X
        for fs_dir in (tag, sub):
            if src.exists() or not tar.exists():
                break
            member = f"{tag}/sourcedata/freesurfer/{fs_dir}/mri/{a.name}.mgz"
            subprocess.run(["tar", "-xzf", str(tar), "-C", str(mri), "--strip-components=5", "--occurrence=1", member],
                           check=False, capture_output=True)
        if not src.exists():
            anat = fmriprep_dir / sub / f"ses-{tag.split('_ses-')[1]}" / "anat"
            if (anat / "..").exists() and any(anat.glob(f"{tag}*_desc-preproc_T1w.nii.gz")):
                no_fs.append(tag)   # fMRIPrep anatomy exists, FreeSurfer does not
                if fallback:
                    try:
                        t1_from_fmriprep.build(anat, tag, out, fp_img, fs_lic, os.environ.get("L_SCRATCH") or tempfile.gettempdir())
                        stats["from_fmriprep"] += 1
                        print("FROM_FMRIPREP", tag, "(no FreeSurfer: substitute built from desc-preproc_T1w)", file=sys.stderr)
                    except Exception as e:  # report and go on with the other sessions
                        stats["missing"] += 1
                        print("MISSING", tag, f"(fMRIPrep substitute failed: {e})", file=sys.stderr)
                    continue
                if (sub[4:], tag.split("_ses-")[1]) in approved_no_fs:
                    # run without FreeSurfer on purpose (tools/no_freesurfer.sh): reported, not a failure of this step
                    stats["no_freesurfer"] += 1
                    print("NO_FREESURFER", tag, "(listed in no_freesurfer_sessions.tsv)", file=sys.stderr)
                    continue
            stats["missing"] += 1
            print("MISSING", tag, file=sys.stderr)
            continue
        stats["extracted"] += 1
    mgz = nib.load(str(src))
    data = np.asanyarray(mgz.dataobj)
    nii = nib.Nifti1Image(data, mgz.affine)
    nii.set_data_dtype(data.dtype)
    nii.header.set_xyzt_units("mm", "sec")
    tmp = out.with_name(out.name.replace(".nii.gz", ".part.nii.gz"))
    nii.to_filename(str(tmp))
    chk = nib.load(str(tmp))
    if np.array_equal(np.asanyarray(chk.dataobj), data) and np.allclose(chk.affine, mgz.affine):
        tmp.rename(out)
        out.with_suffix("").with_suffix(".json").write_text(json.dumps(
            {"tag": tag, "source": f"freesurfer_{a.name}.mgz", "file": str(src)}, indent=2) + "\n")
        stats["converted"] += 1
    else:
        tmp.unlink()
        stats["mismatch"] += 1
        print("MISMATCH", tag, file=sys.stderr)
print(f"task {a.task_id}/{a.n_tasks}: {len(tags)} sessions; {stats} -> {out_dir}")
if no_fs:
    lst = root / "sessions_without_freesurfer.txt"
    with open(lst, "a") as fh:   # one line per session; several array tasks append (duplicates are harmless)
        fh.write("".join(f"{t}\n" for t in no_fs))
    print(f"NOTICE: {len(no_fs)} session(s) have fMRIPrep anatomy but no FreeSurfer (listed in {lst}).\n"
          "  Preferred: run the structural part again with FreeSurfer (step 1 --anat-only, per session, T1w only, same\n"
          "  image) to get the complete FreeSurfer features and the same anatomy as the other datasets.\n"
          "  Otherwise rerun this step with FALLBACK_FMRIPREP=1: a substitute T1 is built from fMRIPrep's desc-preproc_T1w\n"
          "  (MNI T1 and ROI volumes only; no cortical thickness / area / aseg features; grey levels differ slightly).",
          file=sys.stderr)
sys.exit(1 if stats["mismatch"] or stats["missing"] else 0)

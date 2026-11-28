#!/usr/bin/env python3
"""
Step 8: structural products in one standard space + regional structural numbers, per session (after step 1 / 5).

For every session with a done marker (fmriprep/sub-X_ses-Y.html), from what steps 1 and 5 already wrote (no
registration is recomputed, fMRIPrep's transforms are reused):
  1. MNI T1   brain_nii/<tag>_desc-brain_T1w.nii.gz (FreeSurfer brain.mgz, skull-stripped, FreeSurfer intensities)
              -> MNI152NLin6Asym 1 mm (182 x 218 x 182; the grid of the BOLD and atlas space at 1 mm) with
              fsnative->T1w (rigid, ~identity) + T1w->MNI152NLin6Asym (fMRIPrep's nonlinear .h5), linear
              interpolation, uint8: <out>/mni_t1/<tag>_space-MNI152NLin6Asym_res-1_desc-brain_T1w.nii.gz
  2. ROI volumes for every atlas of 02_denoise_roi_fc (13: cortical and subcortical parts alike; atlases resampled to
              the 1 mm grid with nearest neighbour): vol_total_mm3 = sum of the Jacobian determinant of the
              MNI -> native mapping over the ROI (the ROI's volume in the subject), vol_gm_mm3 = same weighted by
              fMRIPrep's GM probability (label-GM_probseg) warped to MNI.  <out>/sessions/<tag>/roi_volumes.tsv
  3. Cortical surface numbers for the Schaefer2018 7-network parcellations 100/200/300/400 (fsaverage annotations
              in fsaverage_annots/, CBIG): annotation mapped to the subject's sphere.reg (mri_surf2surf) and
              mris_anatomical_stats with the flags recon-all 7.3.2 uses for ?h.aparc.stats (thickness, area, gray
              volume, ... per parcel).  <out>/sessions/<tag>/?h.Schaefer2018_<N>Parcels_7Networks_order.stats
              The FreeSurfer subject dir comes from fmriprep_ses_tars/<tag>.tar.gz (surf, label, mri, stats only).
  4. QC row: Dice of the MNI T1 brain with the template brain mask, correlation with the template T1 inside it,
              native brain volume vs the Jacobian-integrated volume.  <out>/sessions/<tag>/qc.tsv
Subcortical and cortical tables are separate on purpose: any cortical parcellation can be combined with any
subcortical set when the data are used (aggregate_smri.py writes one table per atlas).
Tools: ANTs and FreeSurfer 7.3.2 from the fMRIPrep image (FMRIPREP_IMG); Python from pyenv.sh.
Usage: smri_mni.py --data-root D [--sessions-file F] [--task-id i --n-tasks n] [--out-dir D/smri_mni] [--threads 2]
Each session ~2-4 min on 2 CPUs; existing sessions (done marker) are skipped; atomic writes (.part, rename).
Sessions without FreeSurfer (T1 sidecar "source": "fmriprep_preproc_T1w", written by step 5): parts 1, 2 and 4 run as
usual (the substitute T1 already lies on the conformed grid in T1w world coordinates, so no fsnative transform is
applied); part 3 is skipped and the session gets a `no_freesurfer` marker; qc.tsv records t1_source and
surface_stats. aggregate_smri.py then leaves these sessions out of the cortex tables.
"""
import argparse
import json
import csv
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import nibabel as nib
import numpy as np
from nibabel.processing import resample_from_to

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "02_denoise_roi_fc"))
from denoise_roi_fc import ATLAS_FILES  # noqa: E402

SCHAEFER = [f"Schaefer2018_{n}Parcels_7Networks_order" for n in (100, 200, 300, 400)]
SPACE = "space-MNI152NLin6Asym_res-1"


def sh(cmd, img, env=None):
    """Run a command inside the fMRIPrep image (ANTs / FreeSurfer)."""
    e = ",".join(f"{k}={v}" for k, v in (env or {}).items())
    full = ["apptainer", "exec", "--cleanenv"]
    for key in ("BIDS_DIR", "DATA_ROOT", "SCRATCH", "L_SCRATCH", "GROUP_HOME", "TEMPLATEFLOW_DIR", "ATLAS_DIR"):
        path = os.environ.get(key)
        if path and Path(path).exists():
            full += ["-B", str(Path(path).resolve())]
    full += ["-B", tempfile.gettempdir()] + (["--env", e] if e else []) + [img, "bash", "-c", cmd]
    r = subprocess.run(full, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"command failed ({r.returncode}): {cmd}\n{r.stderr[-2000:]}")
    return r.stdout


def atomic_nifti(img, dst):
    tmp = f"{dst}.{os.getpid()}.part.nii.gz"   # unique per process: array tasks may build the same cache file at once
    img.to_filename(tmp)
    os.replace(tmp, dst)


def atlas_1mm(name, atlas_dir, tpl, cache):
    """Atlas labels on the 1 mm template grid (nearest neighbour), cached per run."""
    dst = cache / f"{name}_res-1.nii.gz"
    if not dst.exists():
        a = nib.load(str(atlas_dir / ATLAS_FILES[name]))
        a = nib.Nifti1Image(np.rint(np.asarray(a.dataobj)).astype(np.int32), a.affine)
        r = resample_from_to(a, tpl, order=0)
        atomic_nifti(nib.Nifti1Image(np.asarray(r.dataobj).astype(np.int32), tpl.affine), dst)
    return np.asarray(nib.load(str(dst)).dataobj).astype(np.int32)


def fs_subject_from_tar(tar, tag, dest):
    """Extract the FreeSurfer subject (surf, label, mri, stats) of one session from its tar; returns the subject dir."""
    sub, ses = tag.split("_ses-")
    want = re.compile(rf"^{re.escape(tag)}/sourcedata/freesurfer/({re.escape(sub)}(?:_ses-{re.escape(ses)})?)/(surf|label|mri|stats)/")
    name = None
    with tarfile.open(tar, "r|gz") as t:
        for m in t:
            mm = want.match(m.name)
            if mm and (m.isfile() or m.isdir() or m.issym()):   # FreeSurfer keeps some surfaces as relative links
                name = mm.group(1)
                m.name = m.name.split("/sourcedata/freesurfer/", 1)[1]
                t.extract(m, dest, filter="data")
    if name is None:
        raise RuntimeError(f"{tar}: no FreeSurfer subject inside")
    return Path(dest) / name


def parse_stats(path):
    rows = []
    cols = None
    for line in open(path):
        if line.startswith("# ColHeaders"):
            cols = line.split()[2:]
        elif not line.startswith("#") and line.strip():
            rows.append(dict(zip(cols, line.split())))
    return rows


def one_session(tag, a, tpl, tpl_mask, tpl_t1, cache):
    sub, ses = tag.split("_ses-")
    out = a.out_dir / "sessions" / tag
    if (out / "done").exists():
        return "skip"
    out.mkdir(parents=True, exist_ok=True)
    anat = a.fmriprep_dir / sub / f"ses-{ses}" / "anat"
    t1 = a.t1_dir / f"{tag}_desc-brain_T1w.nii.gz"
    if not t1.exists():
        if (sub[4:], ses) in a.approved_no_fs:
            # run without FreeSurfer on purpose and step 5 built no substitute T1 (FALLBACK_FMRIPREP=0): nothing to do
            return "skip (no FreeSurfer, listed in no_freesurfer_sessions.tsv; no T1 without FALLBACK_FMRIPREP=1 at step 5)"
        raise RuntimeError(f"missing {t1}")
    side = t1.with_suffix("").with_suffix(".json")
    t1_source = json.load(open(side)).get("source", "freesurfer_brain.mgz") if side.exists() else "freesurfer_brain.mgz"
    has_fs = t1_source.startswith("freesurfer") and (a.tar_dir / f"{tag}.tar.gz").exists()

    def one(pattern, skip_space=False):
        # fMRIPrep keeps extra entities of a single T1w in the names (e.g. sub-X_ses-Y_run-01_from-...), so match them
        hits = [p for p in sorted(anat.glob(f"{tag}_*{pattern}")) + sorted(anat.glob(f"{tag}{pattern}"))
                if not (skip_space and "_space-" in p.name)]
        hits = sorted(set(hits))
        if len(hits) != 1:
            raise RuntimeError(f"{anat}: {len(hits)} files match *{pattern}")
        return hits[0]
    x_mni = one("_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5")
    # brain.mgz lives on FreeSurfer's grid (fsnative); the fMRIPrep substitute is conformed in T1w world coordinates
    x_fs = one("_from-fsnative_to-T1w_mode-image_xfm.txt") if t1_source.startswith("freesurfer") else None
    gm = one("_label-GM_probseg.nii.gz", skip_space=True)
    img, tplf = a.fmriprep_img, a.tpl_file
    thr = {"ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS": str(a.threads)}
    with tempfile.TemporaryDirectory(prefix=f"smri_{tag}_", dir=a.work) as w:
        w = Path(w)
        # 1. MNI T1: points of the MNI grid -> T1w (x_mni) -> fsnative (x_fs), the brain_nii grid. antsApplyTransforms
        #    applies the transforms in the order given to the reference points (fMRIPrep: -t anat2std -t bold2anat)
        sh(f"antsApplyTransforms -d 3 -i {t1} -r {tplf} -o {w}/t1.nii.gz -n Linear -t {x_mni}" + (f" -t {x_fs}" if x_fs else ""), img, thr)
        mt = nib.load(str(w / "t1.nii.gz"))
        d = np.clip(np.rint(np.asarray(mt.dataobj)), 0, 255).astype(np.uint8)
        a.mni_dir.mkdir(parents=True, exist_ok=True)
        hdr = nib.Nifti1Header(); hdr.set_data_dtype(np.uint8)
        atomic_nifti(nib.Nifti1Image(d, tpl.affine, hdr), a.mni_dir / f"{tag}_{SPACE}_desc-brain_T1w.nii.gz")
        # 2. Jacobian of the MNI -> native mapping and GM probability in MNI
        sh(f"antsApplyTransforms -d 3 -r {tplf} -t {x_mni} -o [{w}/disp.nii.gz,1] && "
           f"CreateJacobianDeterminantImage 3 {w}/disp.nii.gz {w}/jac.nii.gz 0 0 && "
           f"antsApplyTransforms -d 3 -i {gm} -r {tplf} -o {w}/gm.nii.gz -n Linear -t {x_mni}", img, thr)
        jac = np.asarray(nib.load(str(w / "jac.nii.gz")).dataobj, dtype=np.float64)
        gmp = np.clip(np.asarray(nib.load(str(w / "gm.nii.gz")).dataobj, dtype=np.float64), 0, 1)
        vox = float(np.prod(tpl.header.get_zooms()[:3]))
        rows = []
        for name in ATLAS_FILES:
            lab = atlas_1mm(name, a.atlas_dir, tpl, cache)
            vals = np.unique(lab[lab > 0])
            tot = np.bincount(lab.ravel(), weights=jac.ravel(), minlength=vals.max() + 1) * vox
            gmv = np.bincount(lab.ravel(), weights=(jac * gmp).ravel(), minlength=vals.max() + 1) * vox
            for i, v in enumerate(vals, 1):
                rows.append([name, f"roi_{i:03d}", int(v), round(tot[v], 2), round(gmv[v], 2)])
        with open(out / "roi_volumes.tsv.part", "w", newline="") as f:
            wr = csv.writer(f, delimiter="\t")
            wr.writerow(["atlas", "roi", "label_value", "vol_total_mm3", "vol_gm_mm3"])
            wr.writerows(rows)
        os.replace(out / "roi_volumes.tsv.part", out / "roi_volumes.tsv")
        # 3. Schaefer cortical surface numbers from the session's FreeSurfer subject (skipped without FreeSurfer)
        if not has_fs:
            (out / "no_freesurfer").write_text(f"t1_source={t1_source}; no session tar with a FreeSurfer subject: surface stats skipped\n")
        else:
            fsd = fs_subject_from_tar(a.tar_dir / f"{tag}.tar.gz", tag, w / "fs")
            os.symlink("/opt/freesurfer/subjects/fsaverage", w / "fs" / "fsaverage")
        for atl in (SCHAEFER if has_fs else []):
            sh("for h in lh rh; do "
               f"mri_surf2surf --srcsubject fsaverage --trgsubject {fsd.name} --hemi $h "
               f"--sval-annot {a.annot_dir}/$h.{atl}.annot --tval {fsd}/label/$h.{atl}.annot > /dev/null && "
               f"mris_anatomical_stats -th3 -mgz -noglobal -cortex {fsd}/label/$h.cortex.label "
               f"-f {w}/$h.{atl}.stats -b -a {fsd}/label/$h.{atl}.annot {fsd.name} $h white > /dev/null; done",
               img, {"SUBJECTS_DIR": str(w / "fs"), "FS_LICENSE": a.fs_license})
            for h in ("lh", "rh"):
                n = len(parse_stats(w / f"{h}.{atl}.stats"))
                if n < int(re.search(r"_(\d+)Parcels", atl).group(1)) // 2 - 1:
                    raise RuntimeError(f"{tag} {h}.{atl}: only {n} parcels")
                shutil.copyfile(w / f"{h}.{atl}.stats", out / f"{h}.{atl}.stats")
        # 4. QC
        brain = d > 0
        dice = 2 * (brain & tpl_mask).sum() / (brain.sum() + tpl_mask.sum())
        r = float(np.corrcoef(d[tpl_mask].astype(float), tpl_t1[tpl_mask])[0, 1])
        native = float((np.asarray(nib.load(str(t1)).dataobj) > 0).sum() * np.prod(nib.load(str(t1)).header.get_zooms()[:3]))
        warped = float(jac[brain].sum() * vox)
        with open(out / "qc.tsv", "w") as f:
            f.write("session\tdice_brain_vs_template_mask\tcorr_with_template_T1\tnative_brain_mm3\tjacobian_brain_mm3\tjac_min\tjac_max\tt1_source\tsurface_stats\n")
            f.write(f"{tag}\t{dice:.4f}\t{r:.4f}\t{native:.0f}\t{warped:.0f}\t{jac.min():.3f}\t{jac.max():.3f}\t{t1_source}\t{'yes' if has_fs else 'no'}\n")
    (out / "done").touch()
    return "done"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--sessions-file", type=Path, help="one <tag> per line (default: every session with a marker)")
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--task-id", type=int, default=0)
    ap.add_argument("--n-tasks", type=int, default=1)
    ap.add_argument("--threads", type=int, default=int(os.environ.get("SLURM_CPUS_PER_TASK", "2")))
    a = ap.parse_args()
    dr = a.data_root
    env = os.environ
    a.fmriprep_dir = Path(env.get("FMRIPREP_DIR", dr / "fmriprep"))
    a.t1_dir = Path(env.get("T1_DIR", dr / "brain_nii"))
    a.tar_dir = Path(env.get("TAR_DIR", dr / "fmriprep_ses_tars"))
    a.out_dir = a.out_dir or dr / "smri_mni"
    a.mni_dir = a.out_dir / "mni_t1"
    a.atlas_dir = Path(env.get("ATLAS_DIR", Path(env["GROUP_HOME"]) / "Parcellation"))
    a.annot_dir = HERE / "fsaverage_annots"
    a.fmriprep_img = env.get("FMRIPREP_IMG", str(Path(env["GROUP_HOME"]) / "fmriprep-25.1.3.simg"))
    a.fs_license = env.get("FS_LICENSE", str(Path(env["GROUP_HOME"]) / "FreesurferLicense" / "freesurfer.txt"))
    tf = Path(env.get("TEMPLATEFLOW_DIR", Path(__file__).resolve().parents[3] / "assets" / "templateflow")) / "tpl-MNI152NLin6Asym"
    a.tpl_file = tf / "tpl-MNI152NLin6Asym_res-01_T1w.nii.gz"
    a.work = env.get("L_SCRATCH") or tempfile.gettempdir()
    a.approved_no_fs = set()   # sessions run without FreeSurfer on purpose (tools/no_freesurfer.sh)
    nf = Path(env.get("NO_FS_LIST", dr / "no_freesurfer_sessions.tsv"))
    if nf.exists():
        for line in nf.read_text().splitlines():
            p = line.split()
            if len(p) >= 2:
                a.approved_no_fs.add((p[0].removeprefix("sub-"), p[1].removeprefix("ses-")))
    tpl = nib.load(str(a.tpl_file))
    tpl_t1 = np.asarray(tpl.dataobj, dtype=np.float64)
    tpl_mask = np.asarray(nib.load(str(tf / "tpl-MNI152NLin6Asym_res-01_desc-brain_mask.nii.gz")).dataobj) > 0
    cache = a.out_dir / "atlas_res-1"
    cache.mkdir(parents=True, exist_ok=True)
    if a.sessions_file:
        tags = [l.strip() for l in open(a.sessions_file) if l.strip() and not l.startswith("#")]
    else:
        tags = sorted(p.name[:-5] for p in a.fmriprep_dir.glob("sub-*_ses-*.html"))
    tags = tags[a.task_id::a.n_tasks]
    print(f"{len(tags)} sessions for task {a.task_id}/{a.n_tasks} -> {a.out_dir}", flush=True)
    fails = 0
    for t in tags:
        try:
            print(t, one_session(t, a, tpl, tpl_mask, tpl_t1, cache), flush=True)
        except Exception as e:  # keep going; the failure is listed and the session can be rerun
            fails += 1
            print(f"{t} FAILED: {e}", flush=True)
            with open(a.out_dir / f"failures_task{a.task_id:03d}.tsv", "a") as f:
                f.write(f"{t}\t{str(e).splitlines()[0]}\n")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()

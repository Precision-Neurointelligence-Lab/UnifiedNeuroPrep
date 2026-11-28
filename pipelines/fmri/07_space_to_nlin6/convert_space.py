#!/usr/bin/env python3
"""Resample fMRIPrep BOLD derivatives from MNI152NLin2009cAsym to MNI152NLin6Asym res-2 (the space step 2 reads).

For fMRIPrep outputs made elsewhere with fMRIPrep's default output space. Per run, one antsApplyTransforms call
(ANTs from the fMRIPrep container) with the lab's own template-to-template SyN transform (custom_xfm/, see its
README; the TemplateFlow h5 transform failed our check) onto the TemplateFlow MNI152NLin6Asym res-02 grid
(91 x 109 x 91 at 2 mm = the grid of the atlases in $GROUP_HOME/Parcellation), Lanczos windowed sinc for the BOLD,
GenericLabel for the brain mask. The confounds TSV/JSON do not depend on space and are copied. The BOLD sidecar gets
a "SpaceConversion" record. This adds one interpolation to data that fMRIPrep already resampled once; the measured
effect on ROI time series is in docs/LESSONS.md (section "Space conversion"). When the raw data are available,
running fMRIPrep with --output-spaces MNI152NLin6Asym:res-2 is preferred.

Source layout: <src>/sub-X[/ses-Y]/func/*_space-MNI152NLin2009cAsym[_res-*]_desc-preproc_bold.nii.gz
Destination:   <dst>/sub-X/ses-Y/func/*_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz (+ _desc-brain_mask,
               .json, _desc-confounds_timeseries.tsv/.json), <dst>/sub-X_ses-Y.html marker once every run of the
               session is done (step 2 reads only marked sessions), <dst>/dataset_description.json.
Sources without a session get ses-<--session-if-missing> (default 01) in folder and file names, like the ses-01
view the pipeline uses for single-session datasets. Old fMRIPrep confounds names (_desc-confounds_regressors.tsv,
< 20.2) are copied under the current name.

Usage (the work unit is one subject-session, so a marker is never written for a half-done session):
  convert_space.py --src DIR --dst DIR --list sessions.tsv                      # write the session list only
  convert_space.py --src DIR --dst DIR --list sessions.tsv --task-id I --n-tasks N   # convert one chunk of it
Options: --tasks rest (only task-rest* runs; default: every task), --templateflow DIR, --image fmriprep.simg,
         --interp LanczosWindowedSinc|Linear|BSpline (BOLD), --threads N, --session-if-missing 01, --log-dir DIR
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import nibabel as nib
import numpy as np

SRC_SPACE = "MNI152NLin2009cAsym"
DST_SPACE = "MNI152NLin6Asym"
DST_TAG = f"_space-{DST_SPACE}_res-2"
BOLD_SUFFIX = "_desc-preproc_bold.nii.gz"
DST_SHAPE = (91, 109, 91)
SPACE_RE = re.compile(rf"_space-{SRC_SPACE}(_res-[A-Za-z0-9]+)?")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--src", type=Path, required=True, help="fMRIPrep output directory in MNI152NLin2009cAsym")
    p.add_argument("--dst", type=Path, required=True, help="Target fMRIPrep-layout directory (FMRIPREP_DIR of the study)")
    p.add_argument("--list", type=Path, required=True, help="Session list (TSV: sub, ses, source session dir, n runs)")
    p.add_argument("--task-id", type=int, default=None)
    p.add_argument("--n-tasks", type=int, default=None)
    p.add_argument("--tasks", nargs="*", default=None, help="Task labels to convert (e.g. rest); default all")
    p.add_argument("--session-if-missing", default="01")
    p.add_argument("--templateflow", type=Path,
                   default=Path(os.environ.get("TEMPLATEFLOW_DIR", str(Path(__file__).resolve().parents[3] / "assets" / "templateflow"))))
    p.add_argument("--image", type=Path, default=Path(os.environ.get("FMRIPREP_IMG", f"{os.environ.get('GROUP_HOME', '')}/fmriprep-25.1.3.simg")))
    p.add_argument("--xfm", action="append", default=None,
                   help="Transform file(s) in antsApplyTransforms -t order (repeat the option). Default: the lab's own "
                        "SyN transform in <templateflow>/custom_xfm (1Warp then 0GenericAffine); see custom_xfm/README.md")
    p.add_argument("--interp", default="LanczosWindowedSinc")
    p.add_argument("--threads", type=int, default=int(os.environ.get("SLURM_CPUS_PER_TASK", "1")))
    p.add_argument("--log-dir", type=Path, default=None, help="Default <dst>/../space_convert")
    return p.parse_args()


def sha16(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def split_prefix(name: str) -> Tuple[str, str]:
    """'sub-01_task-rest_dir-AP_space-MNI152NLin2009cAsym_res-2_desc-preproc_bold.nii.gz' -> (prefix, rest-after-space)."""
    m = SPACE_RE.search(name)
    if not m:
        raise ValueError(f"no _space-{SRC_SPACE} in {name}")
    return name[: m.start()], name[m.end():]


def entities(prefix: str) -> Dict[str, str]:
    return dict(kv.split("-", 1) for kv in prefix.split("_") if "-" in kv)


def find_sessions(src: Path, tasks: Optional[List[str]], ses_default: str) -> List[Tuple[str, str, Path, int]]:
    out = []
    for sub_dir in sorted(src.glob("sub-*")):
        if not sub_dir.is_dir():
            continue
        by_ses: Dict[str, Tuple[Path, int]] = {}
        for bold in sorted(sub_dir.rglob(f"*_space-{SRC_SPACE}*{BOLD_SUFFIX}")):
            prefix, _ = split_prefix(bold.name)
            ent = entities(prefix)
            if tasks and not any(ent.get("task", "").startswith(t) for t in tasks):   # prefix: "rest" also matches restAP
                continue
            ses = ent.get("ses", ses_default)
            ses_dir = bold.parent.parent  # .../sub-X or .../sub-X/ses-Y
            d, n = by_ses.get(ses, (ses_dir, 0))
            by_ses[ses] = (d, n + 1)
        for ses, (d, n) in sorted(by_ses.items()):
            out.append((sub_dir.name, ses, d, n))
    return out


def write_list(path: Path, sessions: List[Tuple[str, str, Path, int]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("sub\tses\tsrc_dir\tn_runs\n")
        for sub, ses, d, n in sessions:
            f.write(f"{sub}\t{ses}\t{d}\t{n}\n")


def read_list(path: Path) -> List[Tuple[str, str, Path, int]]:
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines()):
        if i == 0 or not line.strip():
            continue
        sub, ses, d, n = line.rstrip("\n").split("\t")
        rows.append((sub, ses, Path(d), int(n)))
    return rows


def chunk(items: list, task_id: int, n_tasks: int) -> list:
    n_tasks = max(1, min(n_tasks, len(items)))
    if not 0 <= task_id < n_tasks:
        return []
    base, rem = divmod(len(items), n_tasks)
    start = task_id * base + min(task_id, rem)
    return items[start:start + base + (task_id < rem)]


def valid_4d(path: Path) -> bool:
    try:
        img = nib.load(str(path))
        return img.ndim == 4 and tuple(img.shape[:3]) == DST_SHAPE and img.shape[3] > 0
    except Exception:
        return False


def valid_3d(path: Path) -> bool:
    try:
        img = nib.load(str(path))
        return tuple(img.shape[:3]) == DST_SHAPE
    except Exception:
        return False


class Ants:
    def __init__(self, image: Path, binds: List[Path], threads: int):
        self.image, self.threads = image, threads
        self.binds = sorted({str(b.resolve()) for b in binds})

    def run(self, args: List[str]) -> None:
        cmd = ["apptainer", "exec", "--cleanenv", "--env", f"ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS={self.threads}"]
        for b in self.binds:
            cmd += ["-B", b]
        cmd += [str(self.image)] + args
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"{' '.join(args[:1])} failed (rc={r.returncode}):\n{r.stdout[-2000:]}")

    def version(self) -> str:
        r = subprocess.run(["apptainer", "exec", "--cleanenv", str(self.image), "antsRegistration", "--version"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return r.stdout.strip().splitlines()[0] if r.stdout.strip() else "unknown"


def apply(ants: Ants, inp: Path, ref: Path, xfms: List[Path], out: Path, interp: str, is_4d: bool) -> None:
    tmp = out.with_name(out.name.replace(".nii.gz", f".part{os.getpid()}.nii.gz"))
    args = ["antsApplyTransforms", "-d", "3", "-e", "3" if is_4d else "0", "-i", str(inp), "-r", str(ref), "-o", str(tmp)]
    for x in xfms:
        args += ["-t", str(x)]
    args += ["-n", interp, "--float", "1", "--default-value", "0", "-v", "0"]
    ants.run(args)
    ok = valid_4d(tmp) if is_4d else valid_3d(tmp)
    if not ok:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"output of antsApplyTransforms unreadable or wrong grid: {out.name}")
    os.replace(tmp, out)


def convert_session(sub: str, ses: str, src_ses_dir: Path, dst: Path, tasks: Optional[List[str]], ants: Ants,
                    ref: Path, xfms: List[Path], xfm_sha: str, ants_ver: str, interp: str, log_rows: List[dict]) -> int:
    func_src = src_ses_dir / "func"
    func_dst = dst / sub / f"ses-{ses}" / "func"
    func_dst.mkdir(parents=True, exist_ok=True)
    n_done = 0
    for bold in sorted(func_src.glob(f"*_space-{SRC_SPACE}*{BOLD_SUFFIX}")):
        prefix, _ = split_prefix(bold.name)
        ent = entities(prefix)
        if tasks and not any(ent.get("task", "").startswith(t) for t in tasks):   # prefix: "rest" also matches restAP
            continue
        if "ses" not in ent:
            new_prefix = prefix.replace(sub, f"{sub}_ses-{ses}", 1)
        else:
            new_prefix = prefix
        out_bold = func_dst / f"{new_prefix}{DST_TAG}{BOLD_SUFFIX}"
        t0 = time.time()
        status = "exists"
        try:
            if not valid_4d(out_bold):
                apply(ants, bold, ref, xfms, out_bold, interp, True)
                status = "converted"
            # brain mask (optional in the source)
            src_mask = bold.with_name(bold.name.replace(BOLD_SUFFIX, "_desc-brain_mask.nii.gz"))
            out_mask = func_dst / f"{new_prefix}{DST_TAG}_desc-brain_mask.nii.gz"
            if src_mask.exists() and not valid_3d(out_mask):
                apply(ants, src_mask, ref, xfms, out_mask, "GenericLabel", False)
            # sidecar of the BOLD
            src_json = bold.with_name(bold.name.replace(".nii.gz", ".json"))
            meta = json.loads(src_json.read_text()) if src_json.exists() else {}
            meta["SpaceConversion"] = {
                "From": SRC_SPACE, "To": f"{DST_SPACE} res-2 (TemplateFlow res-02 grid)",
                "Transforms": [x.name for x in xfms], "TransformSha256_16": xfm_sha, "Interpolation": interp,
                "Tool": ants_ver, "SourceFile": str(bold), "Date": dt.date.today().isoformat(),
                "Note": "second interpolation of an fMRIPrep output; see pipeline docs, section Space conversion"}
            meta["SpatialReference"] = f"TemplateFlow tpl-{DST_SPACE}_res-02_T1w.nii.gz"
            (func_dst / f"{new_prefix}{DST_TAG}_desc-preproc_bold.json").write_text(json.dumps(meta, indent=2))
            # confounds (space independent): current or old fMRIPrep name
            for cand in ("_desc-confounds_timeseries", "_desc-confounds_regressors"):
                tsv = func_src / f"{prefix}{cand}.tsv"
                if tsv.exists():
                    for ext in (".tsv", ".json"):
                        s = func_src / f"{prefix}{cand}{ext}"
                        d = func_dst / f"{new_prefix}_desc-confounds_timeseries{ext}"
                        if s.exists() and not d.exists():   # .part + rename: an existing copy is trusted (2026-11-14)
                            shutil.copy2(s, f"{d}.part")
                            os.replace(f"{d}.part", d)
                    break
            else:
                raise FileNotFoundError(f"no confounds TSV for {bold.name}")
            n_done += 1
        except Exception as e:
            status = f"failed: {e}"
            print(f"[ERROR] {bold.name}: {e}", flush=True)
        log_rows.append({"sub": sub, "ses": ses, "src": str(bold), "dst": str(out_bold), "status": status,
                         "seconds": round(time.time() - t0, 1)})
        print(f"[{status.split(':')[0]}] {out_bold.name} ({log_rows[-1]['seconds']} s)", flush=True)
    return n_done


def main() -> None:
    a = parse_args()
    custom = a.templateflow / "custom_xfm"
    xfms = [Path(x) for x in a.xfm] if a.xfm else [
        custom / f"tpl-{DST_SPACE}_from-{SRC_SPACE}_desc-ours_1Warp.nii.gz",
        custom / f"tpl-{DST_SPACE}_from-{SRC_SPACE}_desc-ours_0GenericAffine.mat"]
    ref = a.templateflow / f"tpl-{DST_SPACE}" / f"tpl-{DST_SPACE}_res-02_T1w.nii.gz"
    for f in xfms + [ref]:
        if not f.exists() or f.stat().st_size == 0:
            sys.exit(f"missing transform/template file: {f} (see {custom}/README.md)")
    if a.task_id is None:
        sessions = find_sessions(a.src, a.tasks, a.session_if_missing)
        write_list(a.list, sessions)
        n_runs = sum(n for *_, n in sessions)
        print(f"{len(sessions)} subject-sessions, {n_runs} runs in {SRC_SPACE} -> {a.list}")
        return
    sessions = read_list(a.list)
    mine = chunk(sessions, a.task_id, a.n_tasks or 1)
    if not mine:
        print(f"task {a.task_id}: nothing assigned"); return
    a.dst.mkdir(parents=True, exist_ok=True)
    log_dir = a.log_dir or a.dst.parent / "space_convert"
    log_dir.mkdir(parents=True, exist_ok=True)
    ants = Ants(a.image, [a.src, a.dst, a.templateflow], a.threads)
    ants_ver, xfm_sha = ants.version(), "+".join(sha16(x) for x in xfms)
    print(f"task {a.task_id}: {len(mine)} sessions; {ants_ver}; transforms {[x.name for x in xfms]} sha256[:16]={xfm_sha}; interp {a.interp}")
    # dataset_description.json of the destination (once)
    dd = a.dst / "dataset_description.json"
    if not dd.exists():
        src_dd = a.src / "dataset_description.json"
        meta = json.loads(src_dd.read_text()) if src_dd.exists() else {"Name": "fMRIPrep derivatives", "BIDSVersion": "1.4.0", "DatasetType": "derivative"}
        meta["SpaceConversion"] = {"From": SRC_SPACE, "To": f"{DST_SPACE} res-2", "Transforms": [x.name for x in xfms],
                                   "TransformSha256_16": xfm_sha, "Interpolation": a.interp, "Tool": ants_ver,
                                   "Source": str(a.src), "Date": dt.date.today().isoformat()}
        dd.write_text(json.dumps(meta, indent=2))
    rows: List[dict] = []
    n_fail = 0
    for sub, ses, d, n_expected in mine:
        n_done = convert_session(sub, ses, d, a.dst, a.tasks, ants, ref, xfms, xfm_sha, ants_ver, a.interp, rows)
        if n_done >= n_expected and n_expected > 0:
            marker = a.dst / f"{sub}_ses-{ses}.html"
            marker.write_text(f"<html><body><p>{sub} ses-{ses}: {n_done} BOLD run(s) resampled from {SRC_SPACE} to "
                              f"{DST_SPACE} res-2 by convert_space.py on {dt.date.today().isoformat()}; source {d}. "
                              f"No fMRIPrep report, no anatomy.</p></body></html>\n")
        else:
            n_fail += 1
            print(f"[WARN] {sub} ses-{ses}: {n_done}/{n_expected} runs done, no marker written", flush=True)
    import csv
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_csv = log_dir / f"converted_task{a.task_id:04d}_{stamp}.tsv"
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["sub", "ses", "src", "dst", "status", "seconds"], delimiter="\t")
        w.writeheader(); w.writerows(rows)
    print(f"wrote {out_csv}; sessions incomplete: {n_fail}")
    if n_fail:
        sys.exit(1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Mark ROIs without BOLD signal as NaN in existing step-2 outputs (runs written before 2026-11-01).

Same rule as 02_denoise_roi_fc/denoise_roi_fc.py: a BOLD voxel is valid if its value changes over time (after the
non-steady-state volumes are cut), the valid mask is put on each atlas grid with nearest-neighbour resampling, and an
ROI with fewer than MIN_ROI_VALID_VOXELS (default 1) valid voxels has no signal. For such an ROI the column of
<run>_roi_ts_<Atlas>.csv and the row and column of <run>_fc_<Atlas>.csv are set to NaN. Nothing else changes: the FC
between two valid ROIs does not depend on any other ROI. Running it again gives the same files.

One array task handles one chunk of the runs (sorted by name) and writes
<ROI_DIR>/no_signal_rois/task<NNNN>.csv with one row per run and atlas that has no-signal ROIs.

If the fMRIPrep folder no longer holds the BOLD (outputs deleted after Box staging), --bold-tars <dir> reads the
BOLD and confounds of each run from <dir>/<sub>_<ses>.tar (the functional session tars of the Box version, step 6).
"""

import argparse
import os
import re
import shutil
import tarfile
import tempfile
import socket
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import pandas as pd
from nilearn.image import index_img, resample_img

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "02_denoise_roi_fc"))
import denoise_roi_fc as pipeline  # noqa: E402


def write_atomic(df: pd.DataFrame, path: Path, index: bool) -> None:
    tmp = f"{path}.part.{socket.gethostname()}.{os.getpid()}"
    df.to_csv(tmp, index=index)
    os.replace(tmp, path)


def bold_from_tar(run: str, tars: Path, tmp_root: Path):
    """Extract the BOLD and its confounds TSV of one run from the session tar <sub>_<ses>.tar; (bold path, tmp dir)."""
    m = re.match(r"(sub-[^_]+_ses-[^_]+)", run)
    if not m:
        return None, None
    tar_path = next((tars / f"{m.group(1)}{ext}" for ext in (".tar", ".tar.gz") if (tars / f"{m.group(1)}{ext}").exists()), None)
    if tar_path is None:
        return None, None
    prefix = run.split("_space-")[0]
    wanted = {f"{run}.nii.gz", f"{prefix}_desc-confounds_timeseries.tsv"}
    tmp = tmp_root / run
    tmp.mkdir(parents=True, exist_ok=True)
    found = {}
    with tarfile.open(tar_path) as tf:
        for member in tf:
            name = os.path.basename(member.name)
            if name in wanted and member.isfile():
                member.name = name   # flat extraction
                tf.extract(member, tmp)
                found[name] = tmp / name
            if len(found) == len(wanted):
                break
    if len(found) != len(wanted):
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None
    return found[f"{run}.nii.gz"], tmp


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--roi-dir", type=Path, required=True)
    p.add_argument("--fmriprep-dir", type=Path, required=True)
    p.add_argument("--atlas-dir", type=Path, required=True)
    p.add_argument("--atlases", nargs="+", default=None, help="Subset of atlas names (default: all).")
    p.add_argument("--bold-tars", type=Path, default=None,
                   help="Folder with <sub>_<ses>.tar session tars (Box rest_fmriprep_func/sessions) for runs whose BOLD is not in --fmriprep-dir.")
    p.add_argument("--task-id", type=int, default=0)
    p.add_argument("--n-tasks", type=int, default=1)
    a = p.parse_args()

    atlas_paths = pipeline.resolve_atlases(a.atlas_dir, a.atlases)
    atlases = {n: nib.load(str(f)) for n, f in atlas_paths.items()}
    labels = {n: np.asanyarray(img.dataobj) for n, img in atlases.items()}
    values = {n: pipeline.atlas_label_values(f) for n, f in atlas_paths.items()}

    # runs with outputs in any atlas folder, and their BOLD files
    runs = set()
    for n in atlas_paths:
        suffix = f"_roi_ts_{n}.csv"
        runs |= {f.name[: -len(suffix)] for f in (a.roi_dir / n).glob(f"*{suffix}")}
    runs = sorted(runs)
    chunk = np.array_split(np.array(runs, dtype=object), max(1, a.n_tasks))[a.task_id] if runs else []
    if not len(chunk):
        print(f"task {a.task_id}: no runs")
        return
    bolds = {pipeline.run_base(b): b for b in a.fmriprep_dir.rglob(f"*{pipeline.BOLD_SUFFIX}")}
    print(f"task {a.task_id}/{a.n_tasks}: {len(chunk)} of {len(runs)} runs, {len(atlas_paths)} atlases", flush=True)

    rows, n_changed = [], 0
    tmp_root = Path(os.environ.get("L_SCRATCH") or tempfile.gettempdir()) / f"mark_no_signal_{os.getpid()}"
    for run in chunk:
        bold = bolds.get(run)
        tmp = None
        if bold is None and a.bold_tars is not None:
            bold, tmp = bold_from_tar(run, a.bold_tars, tmp_root)
        if bold is None:
            print(f"[WARN] {run}: BOLD not found under {a.fmriprep_dir}" + (f" or in {a.bold_tars}" if a.bold_tars else "") + "; left unchanged")
            rows.append({"run": run, "atlas": "", "n_no_signal": -1, "rois": "BOLD not found"})
            continue
        _, _, _, n_drop = pipeline.select_confounds(pipeline.sidecars_for_bold(bold)[0])
        img = nib.load(str(bold))
        img = index_img(img, slice(n_drop, None)) if n_drop else img
        img = nib.Nifti1Image(np.asanyarray(img.dataobj), img.affine)
        valid_img = pipeline.valid_voxel_img(img)
        del img
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
        valid_grid = {}
        for n in atlas_paths:
            ts_path, fc_path = pipeline.expected_outputs(bold, n, a.roi_dir)
            if not (ts_path.exists() and fc_path.exists()):
                continue
            at = atlases[n]
            grid = (tuple(at.shape[:3]), tuple(np.round(at.affine, 6).ravel()))
            if grid not in valid_grid:
                same = at.shape[:3] == valid_img.shape[:3] and np.allclose(at.affine, valid_img.affine)
                valid_grid[grid] = np.asanyarray(valid_img.dataobj) if same else np.asanyarray(
                    resample_img(valid_img, interpolation="nearest", target_shape=at.shape[:3],
                                 target_affine=at.affine).dataobj)
            bad = pipeline.no_signal_columns(valid_grid[grid], labels[n], values[n])
            if not len(bad):
                continue
            ts = pd.read_csv(ts_path)
            fc = pd.read_csv(fc_path, index_col=0)
            if ts.shape[1] != len(values[n]) or fc.shape != (len(values[n]), len(values[n])):
                raise ValueError(f"{run} {n}: CSV sizes {ts.shape} / {fc.shape} do not match {len(values[n])} labels")
            ts.iloc[:, bad] = np.nan
            fc.iloc[bad, :] = np.nan
            fc.iloc[:, bad] = np.nan
            write_atomic(ts, ts_path, index=False)
            write_atomic(fc, fc_path, index=True)
            n_changed += 1
            rows.append({"run": run, "atlas": n, "n_no_signal": len(bad), "rois": ",".join(ts.columns[bad])})
    out = a.roi_dir / "no_signal_rois"
    out.mkdir(exist_ok=True)
    pd.DataFrame(rows, columns=["run", "atlas", "n_no_signal", "rois"]).to_csv(out / f"task{a.task_id:04d}.csv", index=False)
    print(f"task {a.task_id}: {len(chunk)} runs checked, {n_changed} run x atlas pairs marked -> {out}/task{a.task_id:04d}.csv")


if __name__ == "__main__":
    main()

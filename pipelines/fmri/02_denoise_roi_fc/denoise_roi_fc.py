#!/usr/bin/env python3
"""Confound regression + ROI time series + FC for fMRIPrep outputs (nilearn NiftiLabelsMasker).

Per run (*_desc-preproc_bold.nii.gz) and atlas, in one masker call: confound regression with the
CONFOUNDS columns of the fMRIPrep confounds TSV, linear detrend, 0.01-0.1 Hz band-pass, z-score per ROI.
The BOLD is resampled onto the atlas grid (resampling_target="labels"), so the atlases and the BOLD
must be in the same template space (MNI152NLin6Asym for the FSL-MNI152 atlases below).
FC = Pearson correlation of the ROI time series, diagonal set to 0 (no Fisher z).

Outputs per atlas folder <out_dir>/<Atlas>/:
  <run>_roi_ts_<Atlas>.csv   time x ROI, columns roi_001..roi_N
  <run>_fc_<Atlas>.csv       ROI x ROI
  <Atlas>_roi_labels.csv     roi_col -> atlas label value. Columns follow the sorted unique non-zero
                             label values (AAL116: roi_001 = 2001; AAL3v1 has 166 labels in 1..170).
Existing CSV pairs are skipped, so adding an atlas later only computes the new one.
<out_dir>/denoise_settings.json records the settings below; a later run with different settings into the same
out_dir stops with an error instead of mixing outputs.

Non-steady-state volumes (flagged by fMRIPrep in the non_steady_state_outlierXX confound columns, from
--dummy-scans or its own detection) are cut from the start of the BOLD and the confounds before denoising
(DROP_NONSTEADY_STATE). Set it to False to keep them (the setting of the original study pipeline this came
from); all other settings are unchanged from it.

ROIs without BOLD signal (added 2026-11-01). An ROI that lies entirely outside the acquired field of view or in a
signal dropout has no voxel with a time-varying BOLD signal. Its time series and its FC row and column are set to NaN,
in every atlas. Before, the same ROI gave different results depending on the atlas grid:
  - atlas on the BOLD grid (Gordon333, Schaefer100PlusSubcort35): time series of zeros and NaN FC;
  - atlas on another grid (stored LAS, the other 11): the BOLD is resampled with a cubic spline first, the zeros become
    ~1e-17 numerical noise, z-scoring rescales it, and its Pearson FC looks valid (|r| up to 0.6 in an affected run).
Rule: a BOLD voxel is valid if its value changes over time; the valid mask is put on the atlas grid with nearest-neighbour
resampling; an ROI with fewer than MIN_ROI_VALID_VOXELS (default 1) valid voxels has no signal. ROIs with some valid
voxels are kept unchanged. The run summary lists the no-signal ROIs per atlas (column no_signal_rois).
"""

import json
import os
import socket
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import nibabel as nib
import numpy as np
import pandas as pd
from nilearn.image import index_img, resample_img

try:
    from nilearn.maskers import NiftiLabelsMasker
except ImportError:
    from nilearn.input_data import NiftiLabelsMasker


HIGH_PASS = 0.01
LOW_PASS = 0.10
STANDARDIZE = True
USE_RUN_SPECIFIC_BRAIN_MASK = False
DROP_NONSTEADY_STATE = True
NO_SIGNAL_ROIS = "nan"     # ROIs without BOLD signal -> NaN time series and FC (see the module docstring)
MIN_ROI_VALID_VOXELS = int(os.environ.get("MIN_ROI_VALID_VOXELS", "1"))
NONSTEADY_PREFIX = "non_steady_state_outlier"

CONFOUNDS = [
    "csf", "white_matter", "framewise_displacement",
    "t_comp_cor_00", "t_comp_cor_01", "t_comp_cor_02",
    "a_comp_cor_00", "a_comp_cor_01", "a_comp_cor_02", "a_comp_cor_03", "a_comp_cor_04", "a_comp_cor_05",
    "cosine00", "cosine01", "cosine02",
    "trans_x", "trans_y", "trans_z", "rot_x", "rot_y", "rot_z",
]
# Optional (2026-10-25): DENOISE_CONFOUNDS replaces the list for data already cleaned by an official
# pipeline (e.g. ICA-FIX cleaned volumes): "none" = no confound regression, only detrend + band-pass + z-score.
# Unset = the lab's 21 confounds above, outputs unchanged. The list used is written to denoise_settings.json.
if os.environ.get("DENOISE_CONFOUNDS") is not None:
    _v = os.environ["DENOISE_CONFOUNDS"].strip()
    CONFOUNDS = [] if _v.lower() in ("", "none") else [c.strip() for c in _v.split(",") if c.strip()]

# Atlas name -> file in ATLAS_DIR (config.sh), all on the FSL MNI152 2 mm grid.
ATLAS_FILES: Dict[str, str] = {
    "Schaefer100PlusSubcort35": "Schaefer2018_100Parcels_7Networks_order_plusSubcort_FSLMNI152_2mm.nii",
    "Schaefer100PlusSubcortTian16": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S1_MNI152NLin6Asym_2mm.nii.gz",
    "Schaefer200": "Schaefer2018_200Parcels_7Networks_order_FSLMNI152_2mm.nii.gz",
    "Schaefer300": "Schaefer2018_300Parcels_7Networks_order_FSLMNI152_2mm.nii.gz",
    "Schaefer400": "Schaefer2018_400Parcels_7Networks_order_FSLMNI152_2mm.nii.gz",
    "Gordon333": "Gordon333_2mm.nii.gz",
    "Shen268": "Shen268_2mm.nii.gz",
    "AAL116": "AAL116_2mm.nii.gz",
    "AAL3v1": "AAL3v1_2mm.nii.gz",
    "Power264": "Power264_4mmSpheres.nii.gz",  # added 2026-10-23 (10th atlas in $GROUP_HOME/Parcellation, per Yu Zhang)
    # added 2026-10-26 (Yu Zhang put Tian S2-S4 into $GROUP_HOME/Parcellation; user: compute them like the others).
    # Same 100 Schaefer cortical parcels as Tian16 (S1); labels 1..N are subcortical, N+1..N+100 cortical.
    "Schaefer100PlusSubcortTian32": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S2_MNI152NLin6Asym_2mm.nii.gz",
    "Schaefer100PlusSubcortTian50": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S3_MNI152NLin6Asym_2mm.nii.gz",
    "Schaefer100PlusSubcortTian54": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S4_MNI152NLin6Asym_2mm.nii.gz",
}

BOLD_SUFFIX = "_desc-preproc_bold.nii.gz"


def resolve_atlases(atlas_dir: Path, names: Optional[Sequence[str]] = None) -> Dict[str, Path]:
    names = list(names) if names else list(ATLAS_FILES)
    unknown = [n for n in names if n not in ATLAS_FILES]
    if unknown:
        raise ValueError(f"Unknown atlases {unknown}; known: {list(ATLAS_FILES)}")
    paths = {n: atlas_dir / ATLAS_FILES[n] for n in names}
    missing = [f"{n}: {p}" for n, p in paths.items() if not p.exists()]
    if missing:
        raise FileNotFoundError("Missing atlas files:\n" + "\n".join(missing))
    return paths


def bold_files_for_subject(subject_dir: Path) -> List[Path]:
    # Any depth: sub-*/func, sub-*/ses-*/func, or a flat sub-*/ folder.
    bolds = sorted(subject_dir.rglob(f"*{BOLD_SUFFIX}"))
    # Only the atlas space (2026-10-29). fMRIPrep folders made with several --output-spaces hold one preproc BOLD per
    # space; any other space (MNI152NLin2009cAsym, T1w, other resolutions) would be resampled onto the atlas grid
    # silently and give misplaced ROIs. ROI_SPACE="" disables the filter.
    space = os.environ.get("ROI_SPACE", "MNI152NLin6Asym_res-2")
    if space:
        bolds = [b for b in bolds if f"_space-{space}_" in b.name]
    # Per-session layout: fMRIPrep runs once per session, the session is copied into fmriprep/ and
    # fmriprep/sub-X_ses-Y.html is touched last. With REQUIRE_SESSION_MARKER=1, sessions without that marker (still being
    # copied, or not finished) are left for a later run instead of being read half-written.
    if os.environ.get("REQUIRE_SESSION_MARKER") == "1":
        def done(b: Path) -> bool:
            ses = next((p for p in b.parts if p.startswith("ses-")), None)
            return ses is not None and (subject_dir.parent / f"{subject_dir.name}_{ses}.html").exists()
        bolds = [b for b in bolds if done(b)]
    # ROI_ONLY_SESSION=ses-Y restricts the subject to one session (set by post_session.sh for the in-task extraction,
    # so two sessions of one subject finishing at the same time never process each other's runs).
    only = os.environ.get("ROI_ONLY_SESSION")
    if only:
        bolds = [b for b in bolds if only in b.parts]
    return bolds


def run_base(bold_path: Path) -> str:
    return bold_path.name.replace(".nii.gz", "")


def expected_outputs(bold_path: Path, atlas: str, out_dir: Path) -> Tuple[Path, Path]:
    d = out_dir / atlas
    return d / f"{run_base(bold_path)}_roi_ts_{atlas}.csv", d / f"{run_base(bold_path)}_fc_{atlas}.csv"


def get_tr_seconds(img: nib.Nifti1Image, bold_path: Path) -> float:
    # 2026-10-26: the fMRIPrep sidecar RepetitionTime wins over the NIfTI header. fMRIPrep takes TR from the BIDS
    # metadata but copies pixdim[4] from the raw header, so a wrong raw header (e.g. 1.0 s instead of 2.0 s)
    # silently shifted the band-pass by 2x when only the header was read.
    zooms = img.header.get_zooms()
    header_tr = float(zooms[3]) if len(zooms) >= 4 else None
    if header_tr is not None and header_tr > 10:
        header_tr /= 1000.0
    sidecar = bold_path.with_name(bold_path.name.replace(".nii.gz", ".json"))
    json_tr = None
    if sidecar.exists():
        json_tr = json.loads(sidecar.read_text()).get("RepetitionTime")
    if json_tr is not None:
        json_tr = float(json_tr)
        if header_tr is not None and abs(header_tr - json_tr) > 1e-3:
            print(f"[warn] TR: header {header_tr} s != fMRIPrep sidecar {json_tr} s for {bold_path.name}; using the sidecar",
                  flush=True)
        return json_tr
    if header_tr is None:
        raise ValueError(f"TR missing in header and sidecar: {bold_path}")
    return header_tr


def sidecars_for_bold(bold_path: Path) -> Tuple[Path, Path]:
    fname = bold_path.name
    if not fname.endswith(BOLD_SUFFIX):
        raise ValueError(f"Unexpected BOLD filename format: {bold_path}")
    base = fname[: -len(BOLD_SUFFIX)]
    space_pos = base.find("_space-")
    prefix = base if space_pos == -1 else base[:space_pos]
    confounds = bold_path.with_name(f"{prefix}_desc-confounds_timeseries.tsv")
    mask = bold_path.with_name(f"{base}_desc-brain_mask.nii.gz")
    return confounds, mask


def settings() -> Dict[str, object]:
    return {
        "high_pass_hz": HIGH_PASS,
        "low_pass_hz": LOW_PASS,
        "standardize": STANDARDIZE,
        "use_run_specific_brain_mask": USE_RUN_SPECIFIC_BRAIN_MASK,
        "drop_nonsteady_state": DROP_NONSTEADY_STATE,
        "confounds": CONFOUNDS,
        "no_signal_rois": NO_SIGNAL_ROIS,
        "min_roi_valid_voxels": MIN_ROI_VALID_VOXELS,
    }


def check_settings(out_dir: Path) -> None:
    """Write <out_dir>/denoise_settings.json, or stop if it exists with different settings."""
    path = out_dir / "denoise_settings.json"
    current = settings()
    if path.exists():
        previous = json.loads(path.read_text())
        if "no_signal_rois" not in previous:
            # Folder made before 2026-11-01: its existing CSVs still carry the old values for ROIs without signal.
            # Record the new rule (so new runs are allowed) and say how to bring the old runs in line.
            print(f"[WARN] {out_dir}: runs written before 2026-11-01 do not mark ROIs without BOLD signal as NaN; "
                  f"run tools/mark_no_signal_rois.sh for this ROI_DIR, then step 4 again.", flush=True)
            previous = {**previous, "no_signal_rois": NO_SIGNAL_ROIS, "min_roi_valid_voxels": MIN_ROI_VALID_VOXELS,
                        "no_signal_rois_note": "rule added 2026-11-01; older runs need tools/mark_no_signal_rois.sh"}
            tmp = path.with_name(f"{path.name}.{socket.gethostname()}.{os.getpid()}")
            tmp.write_text(json.dumps(previous, indent=2) + "\n")
            os.replace(tmp, path)
        previous = {k: v for k, v in previous.items() if k != "no_signal_rois_note"}
        if previous != current:
            diff = {k: (previous.get(k), v) for k, v in current.items() if previous.get(k) != v}
            raise RuntimeError(f"{out_dir} was made with other settings (old, new): {diff}. "
                               f"Use another ROI_DIR or restore the settings.")
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, indent=2) + "\n")


def n_leading_nonsteady(df: pd.DataFrame) -> int:
    """Number of leading volumes flagged by any non_steady_state_outlierXX column."""
    cols = [c for c in df.columns if c.startswith(NONSTEADY_PREFIX)]
    if not cols:
        return 0
    flagged = df[cols].fillna(0).to_numpy().any(axis=1)
    n = int(np.argmin(flagged)) if not flagged.all() else len(flagged)
    if flagged[n:].any():
        print(f"[WARN] non-steady-state volumes after the leading block are kept: {np.flatnonzero(flagged[n:]) + n}")
    return n


def select_confounds(confounds_tsv: Path) -> Tuple[pd.DataFrame, List[str], float, int]:
    df = pd.read_csv(confounds_tsv, sep="\t")
    selected = [c for c in CONFOUNDS if c in df.columns]
    missing = [c for c in CONFOUNDS if c not in df.columns]
    if CONFOUNDS and not selected:
        raise ValueError(f"No requested confounds found in {confounds_tsv}")
    if missing:
        print(f"[WARN] {confounds_tsv.name}: missing confounds -> {', '.join(missing)}; "
              f"using available {len(selected)} columns.")
    if "framewise_displacement" in df.columns:
        mean_fd = float(pd.to_numeric(df["framewise_displacement"], errors="coerce").mean(skipna=True))
    else:
        mean_fd = float("nan")
    n_drop = n_leading_nonsteady(df) if DROP_NONSTEADY_STATE else 0
    # NaNs (e.g. the first FD/derivative row) -> 0, after cutting the non-steady-state volumes.
    confounds = df[selected].iloc[n_drop:].replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return confounds, selected, mean_fd, n_drop


def atlas_label_values(atlas_path: Path) -> np.ndarray:
    data = np.asanyarray(nib.load(str(atlas_path)).dataobj)
    vals = np.unique(data)
    return vals[vals != 0]


def write_label_map(atlas_path: Path, atlas: str, out_dir: Path) -> np.ndarray:
    values = atlas_label_values(atlas_path)
    path = out_dir / atlas / f"{atlas}_roi_labels.csv"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        # temporary file + rename (2026-11-14): the file is written once and trusted afterwards, so a kill while
        # writing must not leave a truncated label table
        tmp = f"{path}.part.{socket.gethostname()}.{os.getpid()}"
        pd.DataFrame({
            "roi_col": [f"roi_{i:03d}" for i in range(1, len(values) + 1)],
            "label_value": [int(v) if float(v).is_integer() else float(v) for v in values],
        }).to_csv(tmp, index=False)
        os.replace(tmp, path)
    return values


def valid_voxel_img(bold_img: nib.Nifti1Image) -> nib.Nifti1Image:
    """1 where the BOLD value changes over time (voxel inside the acquired brain signal), else 0."""
    data = np.asanyarray(bold_img.dataobj)
    return nib.Nifti1Image((data.max(axis=3) != data.min(axis=3)).astype(np.int16), bold_img.affine)


def no_signal_columns(valid_on_grid: np.ndarray, labels: np.ndarray, label_values: np.ndarray) -> np.ndarray:
    """Column indices (ordered like label_values) of ROIs with fewer than MIN_ROI_VALID_VOXELS valid voxels."""
    lab = labels.ravel()
    inside = lab != 0
    idx = np.searchsorted(label_values, lab[inside])
    n_valid = np.bincount(idx, weights=valid_on_grid.ravel()[inside].astype(np.float64), minlength=len(label_values))
    return np.flatnonzero(n_valid < MIN_ROI_VALID_VOXELS)


def extract_one_run_all_atlases(bold_path: Path, atlas_paths: Dict[str, Path], out_dir: Path) -> Dict[str, object]:
    confounds_tsv, mask_path = sidecars_for_bold(bold_path)
    if not confounds_tsv.exists():
        raise FileNotFoundError(f"Missing confounds TSV: {confounds_tsv}")
    confounds_df, confound_cols, mean_fd, n_drop = select_confounds(confounds_tsv)
    img = nib.load(str(bold_path))
    tr = get_tr_seconds(img, bold_path)
    n_volumes = int(img.shape[3])
    if len(confounds_df) + n_drop != n_volumes:
        raise ValueError(f"{confounds_tsv.name} has {len(confounds_df) + n_drop} rows but the BOLD has {n_volumes} volumes")
    bold_img = index_img(img, slice(n_drop, None)) if n_drop else img
    processed, skipped = [], []
    # Speed-up (2026-10-23): read the BOLD once, and resample it once per distinct atlas
    # grid instead of once per atlas. Most atlases here are stored LAS (x step -2) while fMRIPrep writes RAS,
    # so nilearn's resampling_target="labels" would run a full 4D cubic-spline resample for every atlas.
    # The resample call below is the one nilearn's filter_and_extract makes, so the masker then sees an
    # image already on the atlas grid (no-op) and the outputs are unchanged.
    todo = {}
    for atlas, atlas_path in atlas_paths.items():
        ts_out, fc_out = expected_outputs(bold_path, atlas, out_dir)
        ts_out.parent.mkdir(parents=True, exist_ok=True)
        write_label_map(atlas_path, atlas, out_dir)
        if ts_out.exists() and fc_out.exists():
            skipped.append(atlas)
        else:
            todo[atlas] = atlas_path
    if todo:
        bold_img = nib.Nifti1Image(np.asanyarray(bold_img.dataobj), bold_img.affine, bold_img.header)
        valid_img = valid_voxel_img(bold_img)
    on_grid, valid_grid, no_signal = {}, {}, {}

    for atlas, atlas_path in todo.items():
        ts_out, fc_out = expected_outputs(bold_path, atlas, out_dir)
        label_values = write_label_map(atlas_path, atlas, out_dir)
        atlas_img = nib.load(str(atlas_path))
        grid = (tuple(atlas_img.shape[:3]), tuple(np.round(atlas_img.affine, 6).ravel()))
        if grid not in on_grid and atlas_img.shape[:3] == bold_img.shape[:3] and np.allclose(atlas_img.affine, bold_img.affine):
            on_grid[grid] = bold_img   # same grid: nilearn would not resample either
        if grid not in on_grid:
            on_grid[grid] = resample_img(bold_img, interpolation="continuous",
                                         target_shape=atlas_img.shape[:3], target_affine=atlas_img.affine)
        atlas_bold = on_grid[grid]
        if grid not in valid_grid:
            valid_grid[grid] = (np.asanyarray(valid_img.dataobj) if atlas_bold is bold_img else
                                np.asanyarray(resample_img(valid_img, interpolation="nearest", target_shape=atlas_img.shape[:3],
                                                           target_affine=atlas_img.affine).dataobj))
        # Most atlas files store integer labels as float32. scipy.ndimage.mean then runs np.unique(return_inverse)
        # over all voxels for every volume; with integer labels it bins directly. Same voxel->label assignment
        # and same bincount summation order, so the ROI means do not change.
        lab = np.asanyarray(atlas_img.dataobj)
        if not np.issubdtype(lab.dtype, np.integer) and np.array_equal(lab, np.round(lab)):
            atlas_img = nib.Nifti1Image(lab.astype(np.int32), atlas_img.affine)

        masker = NiftiLabelsMasker(
            labels_img=atlas_img,
            mask_img=str(mask_path) if USE_RUN_SPECIFIC_BRAIN_MASK and mask_path.exists() else None,
            high_pass=HIGH_PASS,
            low_pass=LOW_PASS,
            t_r=tr,
            detrend=True,
            standardize="zscore_sample" if STANDARDIZE else False,
            smoothing_fwhm=None,
            resampling_target="labels",
            keep_masked_labels=True,
        )
        roi_ts = masker.fit_transform(atlas_bold, confounds=confounds_df.values if confounds_df.shape[1] else None)
        if roi_ts.shape[1] != len(label_values):
            raise ValueError(f"{atlas}: {roi_ts.shape[1]} ROI columns but {len(label_values)} atlas labels")
        roi_cols = [f"roi_{i:03d}" for i in range(1, roi_ts.shape[1] + 1)]
        bad = no_signal_columns(valid_grid[grid], np.asanyarray(atlas_img.dataobj), label_values)
        if len(bad):
            roi_ts = roi_ts.copy()   # same dtype as before (float32), so the other columns are written unchanged
            roi_ts[:, bad] = np.nan
            no_signal[atlas] = [roi_cols[i] for i in bad]
        # Local addition: write to a temporary file and rename, so a preempted task never leaves a truncated CSV that
        # a rerun would take as finished. The temporary name is unique per process: two tasks that happen to work on
        # the same run (observed in a concurrent rerun) then each write their own file and the rename stays atomic.
        tag = f"part.{socket.gethostname()}.{os.getpid()}"
        pd.DataFrame(roi_ts, columns=roi_cols).to_csv(f"{ts_out}.{tag}", index=False)
        os.replace(f"{ts_out}.{tag}", ts_out)

        with np.errstate(invalid="ignore", divide="ignore"):
            corr = np.corrcoef(roi_ts.T)
        np.fill_diagonal(corr, 0.0)
        # Rows and columns of no-signal ROIs are already NaN (np.corrcoef of a NaN column); fill_diagonal set their
        # diagonal entries to 0, so put those back to NaN: the whole row and column of a no-signal ROI are then NaN.
        corr[bad, bad] = np.nan
        pd.DataFrame(corr, columns=roi_cols, index=roi_cols).to_csv(f"{fc_out}.{tag}")
        os.replace(f"{fc_out}.{tag}", fc_out)
        processed.append(atlas)
        print(f"Saved {atlas}: {ts_out.name}, {fc_out.name}")

    # Atlases skipped because their CSVs exist: read the no-signal ROIs back from the time series (all-NaN columns, the
    # rule above), so that a rerun row lists the same ROIs as the run that wrote the CSVs (2026-11-14: rerun rows had
    # an empty entry for every skipped atlas, and the newest row wins in merge_roi_fd_summaries.py).
    for atlas in skipped:
        ts_old = pd.read_csv(expected_outputs(bold_path, atlas, out_dir)[0])
        bad_cols = [c for c in ts_old.columns if ts_old[c].isna().all()]
        if bad_cols:
            no_signal[atlas] = bad_cols
    no_signal = {a: no_signal[a] for a in atlas_paths if a in no_signal}
    return {
        "bold_file": bold_path.name,
        "bold_path": str(bold_path),
        "confounds_file": confounds_tsv.name,
        "brain_mask_file": mask_path.name if mask_path.exists() else None,
        "tr_seconds": tr,
        "n_volumes": n_volumes,
        "n_nonsteady_dropped": n_drop,
        "mean_fd": mean_fd,
        "high_pass_hz": HIGH_PASS,
        "low_pass_hz": LOW_PASS,
        "standardize": STANDARDIZE,
        "use_run_specific_brain_mask": USE_RUN_SPECIFIC_BRAIN_MASK,
        "drop_nonsteady_state": DROP_NONSTEADY_STATE,
        "confounds_used": ",".join(confound_cols),
        "atlases_processed": ",".join(processed),
        "atlases_skipped_existing": ",".join(skipped),
        "no_signal_rois": ";".join(f"{a}:{','.join(c)}" for a, c in no_signal.items()),
    }

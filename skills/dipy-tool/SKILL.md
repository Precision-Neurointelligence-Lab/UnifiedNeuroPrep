---
name: dipy-tool
description: "This skill should be used for ANY DIPY or Python diffusion step, even one call: gradient tables and b0 thresholds, patch2self / mppca / localpca / nlmeans denoising, median_otsu brain masks, TensorModel and DKI fits, FA / MD / RD / AD maps, ROI statistics with a label image, CSD and tracking. It contains exact calls, value-range checks and pitfalls, so open it before writing DIPY code."
when_to_use: "Example requests: denoise a DWI with DIPY; make a brain mask with median_otsu; fit DTI and save FA/MD; ROI-wise FA statistics; CSD tractography in DIPY."
---

# dipy-tool

Tested DIPY knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Core recipe
```python
import numpy as np; from dipy.io.image import load_nifti, save_nifti
from dipy.io.gradients import read_bvals_bvecs; from dipy.core.gradients import gradient_table
data, aff = load_nifti('dwi.nii.gz'); bvals, bvecs = read_bvals_bvecs('dwi.bval', 'dwi.bvec')
gtab = gradient_table(bvals, bvecs=bvecs, b0_threshold=50)           # near-zero b counted as b0
from dipy.denoise.patch2self import patch2self; den = patch2self(data, bvals)   # or mppca / localpca; nlmeans + estimate_sigma
from dipy.segment.mask import median_otsu
_, mask = median_otsu(den, vol_idx=np.where(gtab.b0s_mask)[0], median_radius=4, numpass=4)
import dipy.reconst.dti as dti; sel = bvals <= 1500                   # DTI on b <= ~1000-1500 only
fit = dti.TensorModel(gradient_table(bvals[sel], bvecs=bvecs[sel], b0_threshold=50)).fit(den[..., sel], mask=mask)
for k, v in {'fa': np.clip(fit.fa, 0, 1), 'md': fit.md, 'rd': fit.rd, 'ad': fit.ad}.items():
    save_nifti(f'dti_{k}.nii.gz', np.nan_to_num(v).astype(np.float32), aff)
```
ROI statistics: label image on the same grid (check shape and affine), mean/median per label inside the mask -> CSV.
Checks: FA in [0, 1]; white-matter MD about 0.6-1.0e-3 mm2/s; mask covers the brain; colour-FA orientation sane.

## Outputs and validation
- Every written file exists and is non-empty; maps have the DWI's 3D shape and affine.
- FA within [0,1] (no NaN after clipping); WM median FA ~0.4-0.5; MD ~0.7-0.9e-3 mm2/s in WM, ~3e-3 in ventricles (b in s/mm2; ~0.7 means ms/um2).
- Mask fraction plausible (brain ~ 1-1.7 L of voxels x voxel volume); ROI table: one row per label, labels with zero voxels reported as `n/a`, never 0.
- Script exits non-zero on any failed assertion; log the DIPY version (`dipy.__version__`).

## Pitfalls
- `gradient_table(bvals, bvecs)` positional signature changed in recent DIPY: pass `bvecs=` by keyword.
- Denoise before motion/eddy correction in a full pipeline; denoising already-corrected data is a compromise - state it.
- Fitting all shells in DTI; using original bvecs after eddy.
- Label image on a different grid (T1/MNI) used without nearest-neighbour resampling.

## More commands and options
```python
# input sanity before any fit
assert data.ndim == 4 and data.shape[3] == len(bvals) == bvecs.shape[0]   # read_bvals_bvecs returns N x 3
b0 = np.where(gtab.b0s_mask)[0]; assert b0.size > 0
save_nifti('mean_b0.nii.gz', data[..., b0].mean(-1).astype(np.float32), aff)
save_nifti('brain_mask.nii.gz', mask.astype(np.uint8), aff)
evals = np.clip(fit.evals, 0, None)                  # small negative eigenvalues -> 0 before any own metric maths
# ROI table per metric: one CSV each (roi_stats_FA.csv, roi_stats_MD.csv, ...)
import pandas as pd
rows = []
for lab in np.unique(labels[labels > 0]):
    v = metric[(labels == lab) & mask]; v = v[np.isfinite(v)]
    rows.append(dict(label=int(lab), name=names.get(int(lab), ''), n_voxels=v.size,
                     mean=v.mean() if v.size else np.nan, median=np.median(v) if v.size else np.nan,
                     std=v.std() if v.size else np.nan,
                     p05=np.percentile(v, 5) if v.size else np.nan, p95=np.percentile(v, 95) if v.size else np.nan))
pd.DataFrame(rows).to_csv('roi_stats_FA.csv', index=False, na_rep='n/a')
```
- When the task already supplies metric maps and a label image, start at the ROI step; do not re-load, re-mask or
  re-fit the DWI.
- DKI (`dipy.reconst.dki.DiffusionKurtosisModel`) needs at least two non-zero shells; NODDI is not part of DIPY's
  standard models, use a dedicated tool.
- Environment: `dipy nibabel numpy scipy pandas` from conda-forge or pip; run with `conda run -n <env> python ...`
  in batch jobs to avoid activation problems.

## Lessons from UnifiedNeuroPrep runs
- Gradient table missing for a session -> never copy another session's, a vendor or an all-b0 table (vectors follow that scan's image axes); get DICOMs or the provider's table and hold the session.
- Gradient norms or axes implausible, non-unit vectors -> check against image orientation and acquisition records before preprocessing; confirm with a tensor fit (V1 along known tracts).
- A "multi-shell" scheme has a different b for nearly every direction -> treat as non-shelled; no rounding into shells; model-free reconstruction (GQI) and non-eddy motion model (SHORELine).
- Shell count differs from distinct b-values -> count with the tool's own clustering (MRtrix: b <= 10 = b0, 80 s/mm2 tolerance, >= 3 volumes); b=700 and 760 may be one shell.
- Split acquisition (`_1_of_3`), some parts without b0 -> parts are runs of one acquisition; a standalone reverse-PE b0 series is a field map (`fmap/*_acq-dwi_epi` + `IntendedFor`).
- Field map only linked by `B0FieldIdentifier`/`B0FieldSource` -> some tools (QSIPrep 1.1.1) use `IntendedFor` only: add it or record "no SDC".
- Denoising window differs between per-run and combined denoising -> record the window when comparing protocols.
- No diffusion weighting (b>500/b0 ratio > 0.90) -> data failure, exclude with reason; tools may only fail obscurely later.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `dwi-preprocessing` skill.

## Checklist before answering
1. Read the task for non-default details (acquisition, metadata, versions, population, sites, missing inputs) and
   state the 2-4 that change the plan most as "detail -> decision".
2. Every requested step becomes a concrete command or line of code; never describe a step the code does not do.
   Use the tool the task names.
3. Every required output gets an exact file name (images, tables, JSON, HTML/PNG QC, logs, BIDS derivatives +
   `dataset_description.json`) inside the requested output folder, and one final check verifies that each exists and
   is plausible.
4. Inputs: take every given input as an explicit argument and use it (a given aparc+aseg, mask, confounds TSV or
   transform): never regenerate, derive or swap it for another route. In code, check every argument and file first;
   if one is absent print exactly `Missing required input: <name>` and exit 1 (no bare exception or argv
   IndexError). Check geometry, units and counts and stop on a mismatch; never overwrite a header to force a match.
   Name the 1-3 options that change the result and the default chosen.
5. Coded, not described: every check, log, branch, export, QC page and fallback you mention is in the code; no `...`
   placeholders in commands. Background or Slurm runs: checks run after completion (`sbatch --wait`, a dependent job
   or a separate check script), never right after the submission. Checks fail loudly (assert / exit 1), not with a
   print. Metadata JSON: tool + version, parameters, inputs, output list, timestamp. Float results from an
   integer-typed header: `set_data_dtype(np.float32)`.

Tool choice: use exactly the tool the task names; the UnifiedNeuroPrep route is the default only when the task leaves
the tool open.

## Optional: with the UnifiedNeuroPrep CLI

DIPY is not a separate UnifiedNeuroPrep route. The DWI route (QSIPrep, QSIRecon) produces the preprocessed DWI, gradients and mask that the DIPY steps above can start from:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml        # DWI pre-flight findings
./run.sh run project.toml
./run.sh qc project.toml
```

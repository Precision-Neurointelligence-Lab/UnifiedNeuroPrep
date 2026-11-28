---
name: nilearn-tool
description: "This skill should be used for ANY nilearn or Python fMRI analysis step, even one call: load_confounds / load_confounds_strategy, NiftiLabelsMasker, NiftiMasker, NiftiSpheresMasker, ConnectivityMeasure, seed-to-voxel correlation maps, FirstLevelModel / SecondLevelModel, contrasts, atlas ROI time series and connectomes. It contains the tested denoising settings, masker parameters, output formats and checks, so open it before writing nilearn code."
when_to_use: "Example requests: extract ROI time series with an atlas; build a functional connectivity matrix; load fMRIPrep confounds; seed-based correlation map; first-level GLM with nilearn; group-level analysis."
---

# nilearn-tool

Tested nilearn knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Core recipe
```python
import numpy as np, json; from nilearn.interfaces.fmriprep import load_confounds_strategy
conf, sample_mask = load_confounds_strategy(bold, denoise_strategy='scrubbing', motion='full', wm_csf='basic',
                                            fd_threshold=0.5, std_dvars_threshold=1.5)   # or 'simple' / 'compcor'
TR = json.load(open(bold.replace('.nii.gz', '.json')))['RepetitionTime']   # TR from the sidecar
from nilearn.maskers import NiftiLabelsMasker
m = NiftiLabelsMasker(atlas_img, labels=labels, standardize='zscore_sample', detrend=True, t_r=TR, low_pass=0.08)
ts = m.fit_transform(bold, confounds=conf, sample_mask=sample_mask)       # high-pass: fMRIPrep cosines are in conf
from nilearn.connectome import ConnectivityMeasure
fc = ConnectivityMeasure(kind='correlation').fit_transform([ts])[0]; np.fill_diagonal(fc, 0); z = np.arctanh(fc)
```
Seed map: `NiftiSpheresMasker([(0, -52, 26)], radius=8, ...)` for the seed, `NiftiMasker(...)` for the brain, same cleaning,
r = brain.T @ seed / n, `inverse_transform` to a NIfTI. GLM: `FirstLevelModel(t_r=TR, hrf_model='spm', drift_model='cosine',
smoothing_fwhm=6).fit(bold, events=events, confounds=conf).compute_contrast('A - B', output_type='z_score')`.
Checks: ts shape = (kept volumes, n_ROI), no all-zero ROI columns, FC symmetric and finite; save CSV/NPY + JSON settings.

## Outputs and validation
- Per run and atlas: `<run>_roi_ts_<Atlas>.csv` (rows = volumes - n_drop, columns = atlas labels), `<run>_fc_<Atlas>.csv` (square, symmetric, diagonal 0), one `denoise_settings.json` (+ software versions) per run.
- Checks: column count = number of atlas labels; ROI without signal = all-NaN column -> NaN FC row/column, listed; confounds rows = BOLD volumes; header TR vs sidecar warning; per-run run_id, volumes, TR, mean FD recorded.
- Verify one run against a reference output before a whole dataset; delivered series regressed on the delivered confounds give median R^2 < 1e-6.

## Pitfalls
- Filtering or z-scoring ROI means after extraction is not equivalent; confounds must go into the same call.
- `a_comp_cor_*` means CSF components on fMRIPrep <= 20.x confounds; read the TSV header.
- Runs < 34 volumes after dropping fail the filter padlen; leave them out.
- Parameter names (`keep_masked_labels`, `standardize`) change between nilearn releases; check yours.
- Never merge runs here; never concatenate different TR.

## More commands and options
```python
from nilearn import image, plotting
from nilearn.interfaces.fmriprep import load_confounds
# custom strategy; first argument = the fMRIPrep *_desc-preproc_bold.nii.gz path (TSV found next to it), not the TSV
conf, sample_mask = load_confounds(bold, strategy=('motion', 'high_pass', 'wm_csf', 'scrub'),
                                   motion='full', wm_csf='basic', fd_threshold=0.5, std_dvars_threshold=1.5)
clean = image.clean_img(bold, confounds=conf, detrend=True, standardize='zscore_sample',
                        low_pass=0.08, t_r=TR, mask_img=mask)          # cleaned 4D image for voxel-wise work
sm = image.smooth_img(clean, fwhm=6)                                  # voxel-wise maps only, not ROI series
atlas_r = image.resample_to_img(atlas_img, bold, interpolation='nearest')   # labels: never 'continuous'
from nilearn.decomposition import CanICA, DictLearning
ica = CanICA(n_components=20, mask=mask, smoothing_fwhm=6, random_state=0).fit(bold_list); ica.components_img_
from nilearn.regions import Parcellations
par = Parcellations(method='kmeans', n_parcels=100, mask=mask, random_state=0).fit(bold_list)  # 'ward', 'rena'
import pandas as pd; from nilearn.glm.second_level import SecondLevelModel; from nilearn.glm import threshold_stats_img
dm = pd.DataFrame({'intercept': [1] * len(cmaps)})
z = SecondLevelModel().fit(cmaps, design_matrix=dm).compute_contrast('intercept', output_type='z_score')
z_thr, thr = threshold_stats_img(z, alpha=0.05, height_control='fdr')
```
- Maskers resample the atlas to the data grid by default; confirm the fitted label count (`region_ids_`).
- fMRIPrep non-steady-state volumes leave through `sample_mask`; do not also cut them with `image.index_img`.
- zALFF: per-voxel amplitude sum in 0.01-0.08 Hz of the cleaned, unfiltered series, z-scored inside the mask.
- Classification: `ConnectivityMeasure(kind='tangent', vectorize=True, discard_diagonal=True)` fitted inside each
  training fold only; sklearn `SVC` / `LogisticRegression`, cross-validation grouped by subject.
- Figures: `plotting.plot_matrix(fc, labels=labels, vmin=-1, vmax=1)`; `plot_connectome(fc, coords, edge_threshold='95%')`
  with `coords = plotting.find_parcellation_cut_coords(atlas_img)`; `plot_stat_map(z, threshold=3.1)`.
- Finite FC values must lie in [-1, 1].

## Lessons from UnifiedNeuroPrep runs
- TR header vs JSON disagree -> decide with protocol, volumes x TR = scan length, same person's other visits; a wrong TR shifts the band-pass band (real band = nominal x TR used / true TR).
- SliceTiming too long, > TR or in ms -> repair only from agreeing runs of the same protocol; unrecoverable -> no STC, reported.
- Run < 34 volumes, or 34-39 before non-steady-state removal -> leave out (band-pass padlen failure), keep the session's other runs; < ~10 slices -> broken conversion.
- Same scan twice (runs, sessions, subjects) -> compare voxel bytes, not FD/FC; keep the earlier, remove the copy from every table; cross-subject copies need a person.
- `a_comp_cor` meaning differs by fMRIPrep generation -> read every confounds header; never pool unmapped.
- Confounds filtered separately from data -> not equivalent; one step.
- ROI without signal -> NaN, never 0; empty small ROIs common in Power264 and fine Schaefer parcels.
- Short-TR multiband -> respiration inflates FD; do not reuse thresholds tuned at TR 2-3 s.
- FD (Power, fMRIPrep `framewise_displacement`) is in mm (rotations on a 50 mm sphere); scrub thresholds 0.2-0.5 mm. Take the confounds TSV path as an argument; do not guess it from the BOLD name.
- A confounds TSV is GIVEN: use that file. `load_confounds*` read the TSV that sits next to the BOLD by fMRIPrep name, so either assert that path equals the given one, or read the given TSV with pandas and pick the columns (`trans_*`, `rot_*` + derivatives/powers for full motion, `white_matter`, `csf`, `cosine*`), fill the first-row NaNs with 0, and assert rows == BOLD volumes.
- Scrubbing in the GLM as well: `FirstLevelModel` takes no sample mask in older nilearn, so add one spike regressor per censored volume (one-hot column) to the design confounds; state the FD threshold. Same censored set for the masker (`sample_mask`) and the GLM.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `mri-preprocessing` skill.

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

The resting fMRI route of the UnifiedNeuroPrep repository runs fMRIPrep, then the nilearn denoising, atlas ROI time series and FC matrices for every configured atlas:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml
./run.sh run project.toml
./run.sh qc project.toml          # motion, tSNR, overlap, SDC and FC QC
```

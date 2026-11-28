# Resting fMRI FC: the bundled method, atlases and comparability traps

## Denoising (fixed; recorded per output in the denoising settings JSON)

1. Input: fMRIPrep `*_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz` + `*_desc-confounds_timeseries.tsv`.
   Other spaces in the same folder are ignored, so multi-space folders are safe.
2. Drop the leading block of non-steady-state volumes (`non_steady_state_outlierXX`) from BOLD and confounds. No
   `--dummy-scans` is passed to fMRIPrep, so it detects them.
3. Regress 21 confounds: `csf`, `white_matter`, `framewise_displacement`, `t_comp_cor_00-02`, `a_comp_cor_00-05`,
   `cosine00-02`, 6 motion parameters; missing columns are skipped, NaN/inf -> 0.
4. Linear detrend; Butterworth band-pass 0.01-0.1 Hz (order 5, zero-phase) with the TR from the fMRIPrep output
   sidecar (`RepetitionTime`), warning when the NIfTI header disagrees.
5. z-score per ROI; no smoothing, no global signal regression, no scrubbing.
6. ROI = mean of the label's voxels after a cubic-spline resample to the atlas grid when grids differ.
7. FC = Pearson r, diagonal 0, no Fisher z. An ROI without usable signal -> NaN row and column, listed in QC.
Changing any of this means a new output folder; never mix settings in one table.

Data already cleaned by another pipeline (e.g. a release's own ICA-cleaned volumes in the same MNI grid): switch the
confound regression off and keep detrend, band-pass and z-score (`confounds=None` in the masker call; the
UnifiedNeuroPrep FC step reads `DENOISE_CONFOUNDS=none`, or a comma-separated list for another set); write to a
separate output folder and call it partial harmonization. Motion then comes from the release's movement files (rotations in degrees -> radians x 50 mm
for Power FD); runs without motion files get FD = NA and a flag.

## nilearn recipe (one call per run and atlas)

```python
import json, numpy as np, pandas as pd, nibabel as nib
from nilearn.maskers import NiftiLabelsMasker

COLS = ["csf", "white_matter", "framewise_displacement", "t_comp_cor_00", "t_comp_cor_01", "t_comp_cor_02",
        *[f"a_comp_cor_{i:02d}" for i in range(6)], "cosine00", "cosine01", "cosine02",
        "trans_x", "trans_y", "trans_z", "rot_x", "rot_y", "rot_z"]
conf = pd.read_csv(confounds_tsv, sep="\t")
nss = [c for c in conf.columns if c.startswith("non_steady_state_outlier")]
n_drop = 0                                   # leading block of flagged volumes only
if nss:
    flagged = conf[nss].sum(axis=1).to_numpy() > 0
    while n_drop < len(flagged) and flagged[n_drop]:
        n_drop += 1
tr = json.load(open(bold_json))["RepetitionTime"]          # sidecar TR wins over the NIfTI header
X = conf[[c for c in COLS if c in conf.columns]].iloc[n_drop:].replace([np.inf, -np.inf], np.nan).fillna(0)
bold = nib.load(bold_nii).slicer[..., n_drop:]
masker = NiftiLabelsMasker(atlas_img, standardize="zscore_sample", detrend=True, low_pass=0.1, high_pass=0.01,
                           t_r=tr, resampling_target="labels", keep_masked_labels=True)
ts = masker.fit_transform(bold, confounds=X.to_numpy())     # time x ROI
fc = np.corrcoef(ts.T); np.fill_diagonal(fc, 0)             # no Fisher z
```
Check that the masker keeps one column per atlas label (labels without voxels or signal -> NaN columns, NaN FC rows
and columns), compare the nilearn version's parameter names (`standardize`, `keep_masked_labels`) with your release,
and write `denoise_settings.json` (confound list, filter, TR source, dropped volumes, software versions) next to the
CSVs. Verify one run against an existing reference output before running a dataset.

## The 13 atlases (MNI152NLin6Asym, 2 mm)

Get each atlas from its official release in MNI152NLin6Asym at 2 mm (Schaefer2018 and Tian subcortex releases,
Gordon, Shen, AAL / AAL3, Power spheres), and name files `atlas-<Name>_space-MNI152NLin6Asym_dseg.nii.gz` with one
label table per atlas. The UnifiedNeuroPrep repository bundles this set.

| Name in outputs | ROIs | Notes |
| --- | --- | --- |
| Schaefer100PlusSubcort35 | 135 | Schaefer100 7-network cortex (columns 1-100) + 35 subcortical/cerebellar ROIs (cerebellum 14, striatum 13, hippocampus 4, amygdala 2, thalamus 2). Where cortex and a subcortical mask overlap the subcortical label wins (205 voxels, 0.16 % of cortex); a label table built "cortex first" therefore lists slightly different sizes. Trust the atlas image over any label spreadsheet. |
| Schaefer100PlusSubcortTian16 / 32 / 50 / 54 | 116 / 132 / 150 / 154 | Schaefer100 + Tian S1-S4. Labels 1..N are SUBCORTICAL and N+1..N+100 cortical, so `roi_001` is subcortical, unlike the 135-ROI atlas. |
| Schaefer200 / 300 / 400 | 200 / 300 / 400 | 7 networks, "order" version |
| Gordon333 | 333 | |
| Shen268 | 268 | |
| AAL116 | 116 | label values 2001..9170: `roi_001` = 2001; use `<Atlas>_roi_labels.csv` |
| AAL3v1 | 166 | labels in 1..170; 35, 36, 81, 82 do not exist |
| Power264 | 264 | 4 mm spheres |
Most files are stored LAS (x step -2, same voxel centres as fMRIPrep's RAS grid); only speed is affected. Do not
reorient atlases to RAS (values change by ~1e-6). Different CPU models differ by ~1e-6 (BLAS) with any code.

## aCompCor names changed meaning across fMRIPrep releases

- <= 20.2: all aCompCor components are `a_comp_cor_XX`, numbered CSF first, then WM, then combined.
- >= 21.0: `a_comp_cor_XX` = combined mask only; `c_comp_cor_XX` = CSF, `w_comp_cor_XX` = WM.
So `a_comp_cor_00-05` regresses CSF components on 20.x confounds and combined-mask components on >= 21 confounds.
Bracket the release from the confounds TSV header when nothing else records it: `rmsd` >= 20.1; `c_comp_cor` /
`w_comp_cor` >= 21.0; `edge_comp` >= 22.0; `aroma_motion` only < 23.1 with `--use-aroma`. Scan EVERY TSV header (first
line only), not a sample: mixed generations occur within one delivery, and some delivered TSVs are empty.

## Similar-looking scripts that are NOT this method (do not pool)

One script in circulation used nilearn `load_confounds(strategy=("motion","high_pass","compcor","scrub"),
motion="full", compcor="anat_combined", n_compcor=5, scrub=0, fd_threshold=0.5)`: 24 motion + 5 combined aCompCor +
all cosines, frames with FD > 0.5 mm and non-steady-state frames removed (variable run length); no detrend, no
low-pass, no z-score (raw units), FC diagonal 1, CSVs without headers, written in place (a killed job leaves a partial
file that skip logic then trusts). Another delivered set had drift removal only (no 0.01 Hz high-pass, no low-pass, no
z-score: ROI means ~600). A third kept ALL volumes although fMRIPrep flagged leading non-steady-state volumes (looked
like a fixed `--dummy-scans` setting elsewhere), and used the header TR, so runs with a wrong header were filtered in
the wrong band. Fingerprint any delivered ROI data before organizing it (mri-data-organization skill).

## MNI152NLin2009cAsym -> MNI152NLin6Asym

fMRIPrep's default output space is MNI152NLin2009cAsym; the bundled atlases are NLin6. Either rerun with
`MNI152NLin6Asym:res-2` (what UnifiedNeuroPrep requests) or resample with a validated transform. The TemplateFlow
`tpl-MNI152NLin6Asym_from-MNI152NLin2009cAsym` transform file was found wrong in that direction; validate any
transform on a few runs against direct NLin6 outputs before use (expected FC agreement in `SKILL.md`, section
"fMRIPrep output made elsewhere"). Alternatively
request `MNI152NLin2009cAsym:res-2` and use your own atlas images in that space.

## Storage formats

Per-run CSVs (`<run>_roi_ts_<Atlas>.csv` time x ROI with `roi_001..` headers, `<run>_fc_<Atlas>.csv`) are the
primary outputs. When collecting many runs into one MATLAB file per atlas, MATLAB v5 caps one variable at 4 GB (a
study with ~11,000 runs failed at Schaefer400: FC ~7 GB, series ~8.5 GB as float32); use v7.3 (HDF5; write with
`hdf5storage`, read with `h5py`, `mat73`, `hdf5storage` or MATLAB `load`; `scipy.io.loadmat` cannot read v7.3). On
Lustre-type file systems set `HDF5_USE_FILE_LOCKING=FALSE`. Before writing, list the runs complete in EVERY atlas once,
so files written while sessions still finish stay consistent across atlases.

## Resources (measured)

One resample per run (~2 min per 400 volumes) then ~6 s per atlas; memory ~3.5 x the BOLD array (400 volumes ~5 GB,
900 ~12 GB). Size work by runs, not subjects (~16 runs per task or ~5 h); after a time-out, fill the gaps once
(complete CSV pairs are skipped).

# Data you did not process: check before organizing or pooling

ROI files from collaborators, data releases or older projects come from different people and pipelines. Show the user
the results of these checks and organize only what matches your method, or what the user explicitly accepts with a
flag ("different processing").

## 1. Label table vs atlas image

Compare names, label values 1..N, left / right against the centroid x of each label, and voxel counts with the atlas
image you use and with the official release of the atlas. Orientation differs between files (LAS vs RAS): compare in
world coordinates. When a label spreadsheet and the atlas image disagree, the image is the reference (one 135-ROI label
table listed "cortex first" voxel counts while the atlas actually gave overlapping voxels to the subcortical labels;
same labels and order otherwise).

## 2. Processing fingerprint from the series themselves

- z-scored per ROI (mean 0, sd 1, sd with ddof=1)? FC equal to corr(series), diagonal 0 or 1?
- Volumes per run equal to the confounds rows (no volumes cut) or fewer (non-steady-state volumes or scrubbing)?
- Band-pass: average power spectrum in cycles/sample (`scripts/check_roi_order.py --ts`). A 0.01-0.1 Hz low-pass puts
  the edge at 0.1 x TR cycles/sample with ~0 power above it; no edge = no low-pass. The edge only gives a LOWER bound
  for TR (BOLD power falls before the cutoff: reference data at TR 1.4 s showed 1.31, at 2.0 s 1.1-1.6), so use it to
  show that a low-pass exists and the protocol TR is plausible, not to measure TR.
- Re-filter test: detrend + the same Butterworth 0.01-0.1 Hz (order 5, zero-phase) applied to the delivered series.
  Already band-passed data keep ~94 % of the variance and FC r ~0.998; unfiltered data lose about a third (64 % kept,
  r 0.95 in one delivery).
- Share of power above 0.1 x TR cycles/sample per run: < 5 % in 95 % of correctly filtered runs; 30 % or more means no
  low-pass.
- Orthogonality to the filtered confounds (R^2 ~1e-16 when the same confounds were regressed) identifies the confound
  set; scanning candidate TRs for the best orthogonality identifies the TR actually used per run (it exposed runs
  filtered with a wrong header TR).

## 3. ROI order

`scripts/check_roi_order.py` compares connectivity profiles of the delivered group-mean FC with your own reference FC
(your method, the known atlas file, a few dozen runs from any dataset), with a reference-vs-reference positive control
and an optional deliberately permuted negative control. Expected: one-to-one for all columns; tiny ROIs (1-9 voxels)
may swap even between two of your own references. Left/right swaps of homologous regions with near-identical profiles
(e.g. cerebellar networks) are NOT detectable from FC: their side rests on check 1.

## 4. Software version

Delivered ROI files rarely record it. Evidence that exists:
- the MATLAB v5 header (`head -c 116 file.mat`): `Platform: posix` = written by Python scipy; MATLAB writes
  `GLNXA64` / `MACI64` / `PCWIN64`, plus a creation date;
- the fMRIPrep confounds TSV header brackets the release: `rmsd` >= 20.1; `c_comp_cor` / `w_comp_cor` >= 21.0;
  `edge_comp` >= 22.0; `aroma_motion` only < 23.1 with `--use-aroma`. Scan every TSV header in the delivery (first
  line only), not a sample, since mixed generations occur and some files are empty;
- `fmriprep.toml`, `dataset_description.json` (`GeneratedBy`), HTML reports and logs when delivered;
- for anatomy: the FreeSurfer build stamp and the `recon-all` command line in `recon-all.log` (subject's `scripts` folder).
Same column names can mean different regressors across releases, so note the generation when mixing: up to 20.2
all aCompCor components are `a_comp_cor_XX` (CSF first, then WM, then combined); from 21.0 `a_comp_cor_XX` is the
combined mask only, with `c_comp_cor_XX` = CSF and `w_comp_cor_XX` = WM. A fixed `a_comp_cor_00-05` regression
therefore removes CSF components on 20.x confounds and combined-mask components on >= 21 confounds.

## 5. Anatomy from elsewhere

Accept FreeSurfer only per session (or a subject-level run that saw one session); an anatomy averaged across visits
does not belong to a single visit. Check the T1w selection rule they used (e.g. "T1 named by its sidecar first, then
judged from the image, then the lowest run"), the skull-strip route (fMRIPrep's ANTs mask vs FreeSurfer watershed), the
`--anat-only` / output-space settings, and the FreeSurfer build. Their T1w selection checks contrast, not identity:
verify identity separately (SKILL.md).

## 6. Typical outcomes

- Same method and atlas, verified order and identity: organize, note the software version.
- Same atlas, different denoising (no z-score, no low-pass, scrubbing, different confounds): do not pool with your
  outputs; options for the user: ask the owner for the fMRIPrep functional outputs (then re-extract with your method),
  organize flagged as different processing, or leave out.
- Only ROI series, no confounds, no BOLD: the atlas set cannot be extended; subcortical signals cannot be derived from
  cortical tables.
- Runs with fewer ROI columns than the atlas and no record of which were dropped: cannot be labelled; index only
  (`incomplete_roi_set`), never organized as the full atlas.
- Empty ROIs (all-zero series outside the release's brain mask) -> NaN FC rows / columns: list them per run and tell
  users of the affected atlases.

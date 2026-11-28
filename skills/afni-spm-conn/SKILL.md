---
name: afni-spm-conn
description: "This skill should be used for ANY AFNI, SPM, CAT12 or CONN toolbox task: afni_proc.py blocks and censoring, 3dTshift/3dvolreg, SPM/CAT12 segmentation, DARTEL/Shooting, VBM, SPM first-level GLM and DCM effective connectivity, CONN batch (setup, denoising, ROI-to-ROI, seed-to-voxel), MNI normalization, group-level statistics. It contains tested settings and checks, so open it before writing AFNI, SPM, CAT12 or CONN code."
when_to_use: "Example requests: afni_proc.py resting-state pipeline; CAT12 VBM; SPM first-level GLM; DCM or other effective connectivity; CONN toolbox ROI-to-ROI connectivity; group-level fMRI statistics; align fMRI to MNI152."
---

# afni-spm-conn

Tested AFNI / SPM / CAT12 / CONN knowledge from UnifiedNeuroPrep runs plus the public documentation.

## More commands and options
- Route: the task names CONN (or SPM / AFNI) -> answer with that tool (`conn_batch`, SPM batch, `afni_proc.py`), even for a plain ROI FC matrix; do not switch to nilearn. Only a task that leaves the tool open may use nilearn for ROI FC.
- Headless: `matlab -batch "addpath('/path/spm12'); addpath('/path/conn'); conn_rest_batch"`; record `spm('Ver')` and the CONN release. SPM reads only uncompressed `.nii`: gunzip inputs.

CONN batch (setup -> denoising -> first level):
```matlab
clear batch; batch.filename = fullfile(pwd, 'conn_rest.mat');
batch.Setup.isnew = 1; batch.Setup.nsubjects = N; batch.Setup.RT = TR;
batch.Setup.functionals{s}{1} = 'sub-01_task-rest_bold.nii';      % {subject}{session}
batch.Setup.structurals{s} = 'sub-01_T1w.nii';
batch.Setup.rois.names = {'atlas'}; batch.Setup.rois.files{1} = 'atlas.nii';  
batch.Setup.rois.multiplelabels = 1;                % labels from atlas.txt next to atlas.nii
batch.Setup.conditions.names = {'rest'};
batch.Setup.conditions.onsets{1}{s}{1} = 0; batch.Setup.conditions.durations{1}{s}{1} = inf;
batch.Setup.covariates.names = {'motion'}; batch.Setup.covariates.files{1}{s}{1} = 'motion.txt';
batch.Setup.preprocessing.steps = 'default_mni';    % raw data only; omit for preprocessed input
batch.Setup.analyses = [1 2];                        % ROI-to-ROI, seed-to-voxel
batch.Setup.done = 1; batch.Setup.overwrite = 'Yes';
batch.Denoising.filter = [0.008 0.09]; batch.Denoising.detrending = 1;
batch.Denoising.confounds.names = {'White Matter', 'CSF', 'motion', 'Effect of rest'};
batch.Denoising.done = 1; batch.Denoising.overwrite = 'Yes';
batch.Analysis.name = 'RRC'; batch.Analysis.type = 3;            % 1 ROI-ROI, 2 seed-voxel, 3 both
batch.Analysis.measure = 1; batch.Analysis.weight = 2;           % bivariate correlation, hrf weighting
batch.Analysis.sources = {};                                      % all ROIs
batch.Analysis.done = 1;
conn_batch(batch);
```
- WM/CSF confounds are aCompCor components (5 each by default; `confounds.dimensions`, `confounds.deriv` change that). CONN preprocessing adds `realignment` and `scrubbing` (ART outliers) covariates; for fMRIPrep input pass your own motion/outlier columns from the confounds TSV as first-level covariates.
- Outputs: `conn_rest/results/firstlevel/RRC/resultsROI_Subject001_Condition001.mat` (`Z` = Fisher-z matrix, `names`, `names2`), `BETA_Subject001_Condition001_Source001.nii` seed maps; denoised ROI series under `results/preprocessing/`. Check: `Z` square over the intended ROIs, finite off-diagonal, label count = atlas; FC histogram roughly centred on 0 after denoising.
- Group level: `batch.Results` with between-subjects and between-conditions effects/contrasts.

Effective connectivity:
- gPPI in CONN: task conditions with onsets/durations, `batch.Analysis.modulation = 1`, `measure = 3` (bivariate regression), `batch.Analysis.conditions = {...}`.
- SPM DCM (task): first-level GLM -> VOIs (`spm_regions` or batch `spm.util.voi`, adjusted for an effects-of-interest F-contrast) -> `DCM = spm_dcm_specify(SPM, xY, s)` with `s.a/b/c/d`, `s.TE` (s), `s.delays`, `s.nonlinear`, `s.two_state`, `s.stochastic`, `s.centre` -> `spm_dcm_estimate(DCM)`.
- Resting state: spectral DCM (`s.induced = 1`, no driving inputs) estimated with `spm_dcm_fmri_csd(DCM)`.
- Group: `PEB = spm_dcm_peb(GCM, M)`, `BMA = spm_dcm_peb_bmc(PEB)`; check explained variance with `spm_dcm_fmri_check`. Lag-based Granger causality on BOLD is confounded by regional HRF differences: state this if asked for it.

MNI alignment:
- SPM12: coregister mean EPI to T1 (`spm.spatial.coreg.estimate`), segment T1 (`spm.spatial.preproc`, forward deformation `y_*.nii`), apply with `spm.spatial.normalise.write` (`subj.def`, `woptions.vox = [2 2 2]`). SPM's MNI (TPM) space is close to but not identical with MNI152NLin2009cAsym / NLin6Asym: name the space and keep atlases in the same one.
- AFNI: `@SSwarper -input T1.nii.gz -base MNI152_2009_template_SSW.nii.gz -subid s01`, then `afni_proc.py ... -tlrc_base MNI152_2009_template_SSW.nii.gz -tlrc_NL_warp -tlrc_NL_warped_dsets anatQQ.s01.nii awpar.s01.aff12.1D anatQQ.s01_WARP.nii -volreg_tlrc_warp`.
- Verify: mean EPI edges over the template, grid/space in the header (`3dinfo -space`, `fslhd`), atlas resampled with nearest neighbour to the BOLD grid before extraction.

## Lessons from UnifiedNeuroPrep runs
- The rows for this tool are in `references/lessons.md`; open `references/lessons-index.md` first and read only the listed lines.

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

UnifiedNeuroPrep does not wrap AFNI, SPM, CAT12 or CONN. Its resting fMRI route (fMRIPrep + nilearn ROI time series and FC) is the route when the task leaves the tool open:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml
./run.sh run project.toml
```

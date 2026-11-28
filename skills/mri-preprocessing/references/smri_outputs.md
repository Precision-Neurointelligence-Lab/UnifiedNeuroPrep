# sMRI outputs: skull-stripped T1, FreeSurfer tables, extra atlases

## How fMRIPrep + FreeSurfer make the skull-stripped images (checked on FreeSurfer 7.3.2 outputs)

1. fMRIPrep denoises the T1w with ANTs and calls `recon-all -autorecon1 -noskullstrip`: conform (`orig.mgz`),
   Talairach, bias correction (`nu.mgz`; FreeSurfer 7.3 also runs ANTs N4), first normalisation (`T1.mgz`, with
   skull). FreeSurfer's own watershed skull strip is NOT run.
2. fMRIPrep's ANTs brain extraction is resampled to `T1.mgz` and multiplied with it: `brainmask.mgz` (equal to
   `T1.mgz` inside the mask, 0 outside).
3. `-autorecon2-volonly`: atlas normalisation (`norm.mgz`), then `mri_normalize -mprage -aseg aseg.presurf.mgz -mask
   brainmask.mgz norm.mgz brain.mgz`: **brain.mgz** has exactly the brain voxels of brainmask.mgz (Dice 1.0) with
   aseg-guided intensities (white matter 110). Surfaces are built from it.
4. fMRIPrep's own outputs stay on the acquisition grid: `desc-preproc_T1w` (N4, with skull) and `desc-brain_mask`
   (ANTs mask refined with aseg; Dice ~0.945 with the FreeSurfer mask). `antsdn.brain.mgz` is FreeSurfer's denoised
   brain for white-matter segmentation, not a skull strip.
So the skull boundary comes from ANTs and the intensities of brain.mgz are FreeSurfer's final ones. Deliver
`brain.mgz` converted to NIfTI with nibabel (uint8, 256^3 1 mm, LIA; no resampling, cropping or normalisation; verify
shape, zooms, affine and voxel checksum). Never mix brain.mgz, brainmask.mgz and a standalone watershed brainmask in
one analysis, and never use a subject-level longitudinal template as a per-visit T1.

## FreeSurfer stats files (one set per session)

| Stats file | Content | Regions per hemisphere |
| --- | --- | --- |
| aseg.stats | subcortical, ventricle, cerebellum volumes + global measures (eTIV, BrainSegVol, cortex, white matter) | 45 structures |
| ?h.aparc.stats | Desikan-Killiany | 34 |
| ?h.aparc.a2009s.stats | Destrieux | 74 |
| ?h.aparc.DKTatlas.stats | DKT | 31 |
| ?h.aparc.pial.stats | DK measured on the pial surface | 34 |
| ?h.BA_exvivo(.thresh).stats | Brodmann areas, MT, entorhinal, perirhinal | 14 |
| wmparc.stats, brainvol.stats, ?h.w-g.pct.stats, ?h.curv.stats | white-matter parcels, volume summary, gray/white contrast, curvature | |
Each surface row has NumVert, SurfArea, GrayVol, ThickAvg, ThickStd, MeanCurv, GausCurv, FoldInd, CurvInd.
fMRIPrep's own anatomical derivatives are images only; all region tables come from these stats files. Write one
table per atlas and measure (rows = visits, `subject_id`, `session_id`, then regions), read from each visit's own
FreeSurfer subject.
A common compact table is aseg volumes + DK area / gray volume / thickness per hemisphere plus cortex NumVert,
WhiteSurfArea and MeanThickness (277 columns); stats values may be printed as `911126.0` or `1156594.000000` by
different writers: compare numerically, not as text.

## Atlases recon-all does not compute

Schaefer2018 surface parcels (the cortical part of the fMRI atlases) or any other fsaverage annotation are computed
from the existing subject dir, without rerunning fMRIPrep or recon-all:
```bash
FMRIPREP_IMG=<fmriprep image> FS_LICENSE=<license> ANNOT_DIR=<folder with ?h.<atlas>.annot on fsaverage> \
  bash scripts/annot_stats.sh <subject_dir> Schaefer2018_100Parcels_7Networks_order [<out_stats_dir>]
```
The Schaefer2018 release ships FreeSurfer fsaverage annotations (`?h.Schaefer2018_<N>Parcels_7Networks_order.annot`)
for 100-1000 parcels.
It maps the annotation with `mri_surf2surf` (sphere.reg) and runs `mris_anatomical_stats -th3 -mgz -noglobal -cortex
label/?h.cortex.label -b -a <annot> <subj> ?h white`, the command recon-all 7.3.2 uses for `?h.aparc.stats`, inside
the fMRIPrep image, so the numbers are computed like the subject's own `?h.aparc.stats`. Spot-check one session
(total area and mean thickness close to the aparc table's cortex values) and count mapped parcels per hemisphere: an
annotation that maps to too few parcels on one side must stay out of regional analyses.

## Completion checks

- FreeSurfer done = no `recon-all.error` in the subject's `scripts` folder, a normal done summary, `aparc+aseg.mgz`, and the expected stats
  (19 files including BA_exvivo; aseg + 15 non-BA stats at minimum). `recon-all.done` alone is not success.
- A stricter done check used for anatomy-only runs: "No errors to report" in the report, the MNI T1 present, aseg.stats
  plus >= 19 stats files, and no crash file newer than the report.
- Anatomy-only visits have no BOLD check at all: check them separately, or failed anatomy is packaged as done.
- Prove T1w-only from every `recon-all.log` (subject's `scripts` folder) (`-noT2pial -noFLAIRpial`, no `-T2` / `-FLAIR` input).
- `.mgz` files interrupted mid-write fail `gzip -t`.

## MNI-space images and volumes

Jacobian-weighted total and GM volumes per atlas region come from fMRIPrep's native-to-MNI152NLin6Asym transform
(`--output-spaces MNI152NLin6Asym:res-2`) and the GM probability image: warp the GM map to MNI, compute the Jacobian
determinant of the warp, and sum GM x Jacobian (and Jacobian alone for total volume) per atlas label; keep the
transformed GM and Jacobian maps used. Useful checks of a native->MNI transform: the
log determinant must correlate NEGATIVELY with log(eTIV) (eTIV = 1948106 / det(talairach.xfm)); scaling vs native brain
volume r < -0.9. For image-based models some groups prefer affine-only MNI images (brain.mgz to MNI 1 mm, brain to
brain; several visits of one subject rigidly aligned to one reference visit and one affine, one resampling) while
keeping the numbers from the nonlinear route: name affine and nonlinear images explicitly and never mix them.
Anatomical file names can carry `run-01`: match by pattern. Shared caches written by parallel tasks need per-process
temporary names.

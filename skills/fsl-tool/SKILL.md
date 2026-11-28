---
name: fsl-tool
description: "This skill should be used for ANY task that runs, plans or reviews FSL commands, even a single command: bet, fast, run_first_all, fsl_anat, flirt, fnirt, applywarp, mcflirt, fsl_motion_outliers, feat, melodic, fix, dual_regression, randomise, topup, eddy, dtifit, bedpostx, probtrackx2, xtract, TBSS. It contains tested defaults, exact output file names, version pitfalls and the verification checklist that FSL answers need, so open it before writing any FSL command."
when_to_use: "Example requests: skull-strip a T1 with BET; FAST tissue segmentation; FIRST subcortical segmentation; register to MNI152 with FLIRT/FNIRT; MCFLIRT motion correction; FEAT task GLM; MELODIC or FIX denoising; dtifit tensor maps; bedpostx + probtrackx tractography; TBSS."
---

# fsl-tool

Tested FSL knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Core recipe
```bash
fslreorient2std T1 T1r; robustfov -i T1r -r T1c                         # orientation, crop neck
bet T1c T1_brain -R -f 0.5 -m                                           # brain + _mask; check overlay
fast -t 1 -n 3 -o T1 T1_brain                                           # T1_pve_0 CSF, _pve_1 GM, _pve_2 WM, T1_seg
run_first_all -i T1c -o first                                           # subcortical; add -b only if input is brain-extracted
flirt -in T1_brain -ref $FSLDIR/data/standard/MNI152_T1_2mm_brain -omat T1_2mni.mat -dof 12 -out T1_mni_aff
fnirt --in=T1c --aff=T1_2mni.mat --config=T1_2_MNI152_2mm --cout=T1_2mni_warp
applywarp -i T1c -r $FSLDIR/data/standard/MNI152_T1_2mm -w T1_2mni_warp -o T1_mni
mcflirt -in bold -out bold_mc -plots -rmsrel -rmsabs -meanvol; fsl_motion_outliers -i bold -o fd_conf --fd --thresh=0.5 -p fd.png
dtifit -k data -o dti -m nodif_brain_mask -r bvecs -b bvals --save_tensor  # dti_FA, dti_MD, dti_V1, dti_L1-3
melodic -i func_clean -o melodic.ica --tr=2.0 --nobet --report -d 0
```
Checks: outputs exist with expected dimensions; FA in [0,1]; FIRST/FAST class order by mean intensity; registration overlay
(slicesdir / fsleyes); log versions and commands to JSON. Task GLM: FEAT design.fsf (TR, high-pass 100 s, FILM prewhitening).

## Diffusion with FSL: canonical steps
```bash
set -euo pipefail
# 1 inputs: dwi (AP), b0_PA; acqparams rows: AP "0 -1 0 TRT", PA "0 1 0 TRT" (TRT from JSON TotalReadoutTime)
test "$(fslval dwi dim4)" -eq "$(wc -w < bvals)"
fslroi dwi b0_AP 0 1
fslmerge -t b0_pair b0_AP b0_PA
printf "0 -1 0 %s\n0 1 0 %s\n" "$TRT" "$TRT" > acqparams.txt
# 2 topup (odd dims: --config=b02b0_1.cnf)
topup --imain=b0_pair --datain=acqparams.txt --config=b02b0.cnf \
      --out=topup_res --iout=b0_corr --fout=field_Hz
fslmaths b0_corr -Tmean b0_mean; bet b0_mean b0_brain -m -f 0.2
# 3 eddy
nvol=$(fslval dwi dim4); printf '1 %.0s' $(seq "$nvol") > index.txt
eddy --imain=dwi --mask=b0_brain_mask --acqp=acqparams.txt --index=index.txt \
     --bvecs=bvecs --bvals=bvals --topup=topup_res --out=eddy \
     --repol --cnr_maps [--slm=linear] [--mporder=6 --slspec=slspec.txt]   # s2v: eddy_cuda*
eddy_quad eddy -idx index.txt -par acqparams.txt -m b0_brain_mask -b bvals -g bvecs -f field_Hz -o eddy.qc
# 4 tensor (select b0 + ~1000 shell first for multi-shell: select_dwi_vols)
select_dwi_vols eddy bvals dwi_b1000 0 -b 1000 -obv eddy.eddy_rotated_bvecs
dtifit -k dwi_b1000 -o dti -m b0_brain_mask -r dwi_b1000.bvec -b dwi_b1000.bval --wls --save_tensor --sse
# 5 bedpostx
mkdir -p bpx; cp eddy.nii.gz bpx/data.nii.gz; cp b0_brain_mask.nii.gz bpx/nodif_brain_mask.nii.gz
cp bvals bpx/bvals; cp eddy.eddy_rotated_bvecs bpx/bvecs
bedpostx_datacheck bpx; bedpostx bpx -n 3 -model 2      # -model 1 single-shell; -g with grad_dev
# 6 probtrackx2 / XTRACT
probtrackx2 -s bpx.bedpostX/merged -m bpx.bedpostX/nodif_brain_mask -x seed.nii.gz \
  --waypoints=wp.txt --avoid=exclude.nii.gz -l --onewaycondition --opd -P 5000 --forcedir --dir=ptx
xtract -bpx bpx.bedpostX -out xtract -species HUMAN -stdwarp std2diff.nii.gz diff2std.nii.gz
```
(`select_dwi_vols` flags vary by FSL version; alternatively build the volume list in Python.)

## Diffusion with FSL: outputs and validation
- topup: `topup_res_fieldcoef.nii.gz`, `_movpar.txt`, `b0_corr`, `field_Hz` (smooth, tens of Hz).
- eddy: `eddy.nii.gz` (dim4 = bvals), `eddy.eddy_rotated_bvecs`, `.eddy_movement_rms`, `.eddy_outlier_map`, `.eddy_outlier_report`; `eddy.qc/qc.json` + `qc.pdf`.
- dtifit: `dti_FA` in [0,1], `dti_MD` ~7e-4 in WM, `dti_V1`, `_L1-3`, `_tensor` (6 vols), `_sse`; V1 RGB orientation check.
- bedpostx: `bpx.bedpostX/merged_{th,ph,f}{1,2,3}samples`, `dyads1`, `mean_f1samples`; job logs without errors.
- probtrackx2: `ptx/fdt_paths.nii.gz`, `waytotal` (> 0); normalise `fdt_paths / waytotal`. XTRACT: `xtract/tracts/<tract>/densityNorm.nii.gz`.
- Check every exit status and `test -s` each file; record FSL version (`$FSLDIR/etc/fslversion`).

## More commands and options
- Grid check (mask vs DWI/BOLD): compare `fslval dim1-3` and `pixdim1-3` (or nibabel shape + `np.allclose(affine)`); on a mismatch stop with an error or resample with `flirt -applyxfm -usesqform -interp nearestneighbour`. Never `fslcpgeom` to force it. dtifit: bvecs has 3 rows, bvals/bvecs columns = volumes.
```bash
export FSLOUTPUTTYPE=NIFTI_GZ                          # inputs must be NIfTI; convert DICOM with dcm2niix first
# all-in-one T1 route; writes T1w_anat.anat/ (T1_biascorr, T1_biascorr_brain, T1_fast_pve_*,
# T1_to_MNI_nonlin_field, first_results/); skip parts with --noseg --nosubcortseg --nononlinreg --nocrop
fsl_anat -i T1w.nii.gz -o T1w_anat --clobber          # -t T2 for non-T1 input, --weakbias when the bias field is mild
# FAST tuning: -I bias loop iterations (4), -l bias FWHM mm (20), -H initial MRF smoothness (0.1),
# -B writes the bias-restored image, -b the bias field
fast -t 1 -n 3 -I 4 -l 20 -B -b -o T1w_fast T1w_brain
mcflirt -in bold -out bold_mcf -plots -refvol 0       # default reference = middle volume; .par = 6 motion columns
melodic -i bold_mcf -o melodic.ica --tr=2.0 --nobet --bgthreshold=10 --mmthresh=0.5 --dim=30 --report  # fixed dim
# FIX needs a FEAT-style folder (filtered_func_data.ica, mc/, reg/); threshold 5-20, -m also regresses motion
fix feat_dir.feat /path/to/Standard.RData 20 -m
bedpostx bpx -n 3 -w 1 -b 1000                        # -w ARD weight, -b burn-in iterations
xtract -bpx bpx.bedpostX -out xtract -species HUMAN -str custom_tracts.txt   # -str = own structure list
```
- Rough runtimes: bet 1-3 min, fast 5-15 min, fsl_anat 10-40 min, FEAT 15-90 min, MELODIC 20-120 min,
  topup+eddy 0.5-3 h, bedpostx/probtrackx hours (GPU builds much faster); run long steps as Slurm jobs.
- Use `run_first_all`, not the low-level `first` binary. The FIX training file must match the acquisition (TR,
  resolution); otherwise hand-label a training set.
- Extra checks: no NaN/Inf voxels (nibabel `np.isfinite`), non-empty masks (`fslstats mask -V`), registration
  outline via `slicesdir -p $FSLDIR/data/standard/MNI152_T1_2mm *_mni.nii.gz`.

## Lessons from UnifiedNeuroPrep runs
- A "multi-shell" scheme has a different b for nearly every direction -> treat as non-shelled; no rounding into shells; model-free reconstruction (GQI) and non-eddy motion model (SHORELine).
- EPI field maps with the DWI's own phase encoding -> no reversed PE, no topup; decide before submitting.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `mri-preprocessing`, `dwi-preprocessing`, `flair-wmh` skills.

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

FSL is not a separate UnifiedNeuroPrep route: its tools run inside the DWI route (QSIPrep eddy and topup) and the optional FLAIR regional stage. To run those routes on a BIDS dataset:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml        # ready, skipped and blocked routes
./run.sh run project.toml
./run.sh qc project.toml
```

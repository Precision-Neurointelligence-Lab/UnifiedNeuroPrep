---
name: mrtrix3-tool
description: "This skill should be used for ANY MRtrix3 task, even one command: dwidenoise, mrdegibbs, dwifslpreproc, dwibiascorrect, dwi2mask, dwi2response, dwi2fod, mtnormalise, 5ttgen, tckgen, tcksift2, tck2connectome, labelconvert, fixel-based analysis. It contains the tested order, flags and connectome checks, so open it before writing MRtrix3 commands."
when_to_use: "Example requests: MRtrix3 preprocessing; CSD and FODs; ACT tractography with SIFT2; build a structural connectome; fixel-based analysis."
---

# mrtrix3-tool

Tested MRtrix3 knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Canonical steps
```bash
set -euo pipefail
mrconvert dwi.nii.gz -fslgrad dwi.bvec dwi.bval -json_import dwi.json dwi.mif
mrinfo dwi.mif -shell_bvalues -shell_sizes                 # decides SS3T vs MSMT
dwidenoise dwi.mif den.mif -noise noise.mif                # first, on raw data
mrcalc dwi.mif den.mif -subtract resid.mif
mrdegibbs den.mif unr.mif -axes 0,1                        # in-plane axes of the acquisition
mrconvert b0_PA.nii.gz -json_import b0_PA.json b0_PA.mif
dwiextract unr.mif - -bzero | mrmath - mean b0_AP.mif -axis 3
mrcat b0_AP.mif b0_PA.mif b0_pair.mif -axis 3
dwifslpreproc unr.mif pre.mif -rpe_pair -se_epi b0_pair.mif -pe_dir AP -readout_time 0.05 \
  -eddy_options " --repol --slm=linear" -eddyqc_all eddyqc/    # or -rpe_header / -rpe_all / -rpe_none
dwibiascorrect ants pre.mif unb.mif -bias bias.mif
dwi2mask unb.mif mask.mif
dwi2response dhollander unb.mif wm.txt gm.txt csf.txt -voxels voxels.mif
# multi-shell:
dwi2fod msmt_csd unb.mif -mask mask.mif wm.txt wmfod.mif gm.txt gm.mif csf.txt csf.mif
# single-shell alternative: ss3t_csd_beta1 unb.mif wm.txt wmfod.mif gm.txt gm.mif csf.txt csf.mif -mask mask.mif
mtnormalise wmfod.mif wmfod_n.mif gm.mif gm_n.mif csf.mif csf_n.mif -mask mask.mif
# anatomy: T1 rigidly registered to DWI, header-only transform
dwiextract unb.mif - -bzero | mrmath - mean b0_mean.nii.gz -axis 3
flirt -in b0_mean.nii.gz -ref T1_brain.nii.gz -dof 6 -omat dwi2t1.mat
transformconvert dwi2t1.mat b0_mean.nii.gz T1_brain.nii.gz flirt_import dwi2t1.txt
5ttgen fsl T1.nii.gz 5tt_t1.mif                            # or: 5ttgen hsvs $SUBJECTS_DIR/sub-01 5tt_t1.mif
# aparc+aseg given (no full FreeSurfer dir) -> 5ttgen freesurfer aparc+aseg.mgz 5tt.mif; use the given file, do not rebuild it.
mrtransform 5tt_t1.mif -linear dwi2t1.txt -inverse 5tt.mif
5ttcheck 5tt.mif; 5tt2gmwmi 5tt.mif gmwmi.mif
tckgen wmfod_n.mif tracks.tck -algorithm iFOD2 -act 5tt.mif -backtrack -crop_at_gmwmi \
  -seed_gmwmi gmwmi.mif -select 10000000 -minlength 30 -maxlength 250 -power 0.33
tcksift2 tracks.tck wmfod_n.mif sift2.txt -act 5tt.mif -out_mu mu.txt
tck2connectome tracks.tck nodes_dwi.mif sc_sift2.csv -tck_weights_in sift2.txt -symmetric \
  -assignment_radial_search 2 -out_assignments assign.txt
```
Parcellation into DWI space: see the Connectome sections below.

## Outputs and validation
- `mrinfo X.mif -size -dwgrad`: volumes = gradient rows after every step; `pre.mif` carries rotated gradients.
- `resid.mif` without anatomy; `noise.mif` smooth.
- `eddyqc/` with eddy outputs (quad if installed); `bias.mif` smooth.
- Response files non-empty; `voxels.mif` in WM/GM/CSF; tissue fractions plausible.
- `5ttcheck` passes; 5TT brain-sized and overlaid on b0.
- `tckinfo tracks.tck -count` = selected count = lines in `sift2.txt` (excluding comment); `mu.txt` finite > 0.
- Connectome: N x N, symmetric, finite, nonnegative. Check each command's exit status; record `mrinfo -version`.

## Connectome: canonical steps
```bash
set -euo pipefail
# A) FreeSurfer parcellation (T1 space) -> nodes -> DWI space (header-only rigid)
labelconvert $SUBJECTS_DIR/sub-01/mri/aparc+aseg.mgz $FREESURFER_HOME/FreeSurferColorLUT.txt \
  $MRTRIX_SHARE/labelconvert/fs_default.txt nodes_t1.mif
labelsgmfix nodes_t1.mif T1.nii.gz $MRTRIX_SHARE/labelconvert/fs_default.txt nodes_fix.mif -premasked
mrtransform nodes_fix.mif -linear dwi2t1.txt -inverse nodes_dwi.mif
# B) template atlas (MNI152NLin2009cAsym) -> QSIPrep ACPC/DWI grid, label interpolation
antsApplyTransforms -d 3 -i atlas_MNI2009c.nii.gz -r dwi_ref.nii.gz \
  -t from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5 -n MultiLabel -o atlas_dwi.nii.gz
# renumber to 1..N with a kept table (original label -> node index), e.g. a LUT for labelconvert
labelconvert atlas_dwi.nii.gz atlas_lut.txt atlas_lut_1toN.txt nodes_dwi.mif
# edge weights
tck2connectome tracks.tck nodes_dwi.mif count.csv -assignment_radial_search 2 -symmetric
tck2connectome tracks.tck nodes_dwi.mif sift2.csv -assignment_radial_search 2 -symmetric -tck_weights_in sift2.txt
tck2connectome tracks.tck nodes_dwi.mif sift2_invnodevol.csv -assignment_radial_search 2 -symmetric \
  -tck_weights_in sift2.txt -scale_invnodevol
tck2connectome tracks.tck nodes_dwi.mif length.csv -assignment_radial_search 2 -symmetric -scale_length -stat_edge mean
tcksample tracks.tck fa.mif fa_per_streamline.csv -stat_tck mean
tck2connectome tracks.tck nodes_dwi.mif meanfa.csv -assignment_radial_search 2 -symmetric \
  -scale_file fa_per_streamline.csv -stat_edge mean
```
```python
import numpy as np
mu = float(open("mu.txt").read().split()[0])
C = np.loadtxt("sift2.csv", delimiter=",") * mu          # FBC-like, comparable across subjects*
cov = np.loadtxt("node_coverage.txt")                     # fraction of each node inside DWI mask
C[cov < 0.10, :] = np.nan; C[:, cov < 0.10] = np.nan      # missing, not zero
ok = ~np.isnan(C)
assert C.shape == (len(cov), len(cov))
assert np.isfinite(C[ok]).all() and (C[ok] >= 0).all()
assert np.allclose(np.nan_to_num(C), np.nan_to_num(C).T)
np.fill_diagonal(C, 0)                                     # only if the study uses zero diagonal
np.savetxt("sift2_mu.csv", C, delimiter=",")
```
*mu scaling is comparable only with a group-average response and mtnormalised FODs.

## Connectome: outputs and validation
- `nodes_dwi.mif` overlaid on mean b0/FA (orientation, left-right); fraction of atlas inside the DWI mask (< 85 % = CHECK); labels lost on the DWI grid listed.
- Each CSV N x N, node order = label table; symmetric; NaN only as whole rows/columns of uncovered nodes; no Inf; nonnegative; diagonal policy stated.
- Tractogram and SIFT2 weights from the same attempt (equal counts).

## More commands and options
- Faster later steps: `mrconvert ... -datatype float32 -strides 0,0,0,1`. Always import the rotated gradients of the preprocessed data, never the raw ones.
- HCP-preprocessed input (`T1w/Diffusion/data.nii.gz`, `bvals`, `bvecs`, `nodif_brain_mask.nii.gz`, `T1w/T1w_acpc_dc_restore_brain.nii.gz`, `T1w/aparc+aseg.nii.gz`) is already in T1w ACPC space: skip denoise/preproc and the DWI-T1 transform; `5ttgen fsl T1w_acpc_dc_restore_brain.nii.gz 5tt.mif -premasked`.
- With a 5TT in DWI space, `dwi2response msmt_5tt dwi.mif 5tt.mif wm.txt gm.txt csf.txt -voxels rf_voxels.mif` is an alternative to dhollander.
- A filtered tractogram only when a file is required: `tcksift tracks.tck wmfod_n.mif tracks_sift.tck -act 5tt.mif -term_number N`; otherwise keep all streamlines + SIFT2 weights.
- Viewing: `tckedit tracks.tck -number 200k sub.tck`, `tckconvert sub.tck sub.vtk`, density map `tckmap tracks.tck tdi.mif -vox 1`.
- Tensor maps: `dwi2tensor dwi.mif dt.mif -mask mask.mif; tensor2metric dt.mif -fa fa.mif -adc md.mif -ad ad.mif -rd rd.mif`.
- Tasks starting downstream: a given tractogram -> node image + `tck2connectome` only; given metric maps + atlas -> ROI statistics only (`mrgrid atlas.nii.gz regrid atlas_g.mif -template fa.mif -interp nearest`, then per label `mrcalc atlas_g.mif K -eq roi.mif` and `mrstats fa.mif -mask roi.mif -output mean`). Do not rerun preprocessing or tracking.
- Few directions or one low b-value: CSD is unreliable; keep to tensors and flag it. Missing atlas, label table or registration target -> "Missing required input", not a silent tensor-only substitute.
- Resources: ~30 GB of intermediate `.mif` per subject, 16-32 GB RAM; set `-nthreads` to the allocated CPUs.

## Lessons from UnifiedNeuroPrep runs
- Shell count differs from distinct b-values -> count with the tool's own clustering (MRtrix: b <= 10 = b0, 80 s/mm2 tolerance, >= 3 volumes); b=700 and 760 may be one shell.
- Tiny FreeSurfer vessel label makes the 5TT image a few CSF voxels -> check 5TT size before tracking; fix only in a copy.
- Tracking "ACT" spec never built a 5TT -> require `tckgen -act` in the recorded commands.
- Tractogram and SIFT2 weights from different attempts -> counts must match.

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

The DWI route of the UnifiedNeuroPrep repository runs MRtrix3 inside QSIRecon and writes count, SIFT2, inverse-volume and mean-length matrices per atlas when `connectomes` includes `"mrtrix"` in `[dwi]`:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml
./run.sh run project.toml
./run.sh qc project.toml
```

---
name: wmh-segmentation
description: "This skill should be used for ANY white-matter hyperintensity or FLAIR lesion task: LST-AI, LST-LPA/LGA, BIANCA, SAMSEG, nnU-Net WMH models, WMH-SynthSeg, lesion masks, periventricular/deep split, WMH volume and QC. It contains UnifiedNeuroPrep's tested LST-AI settings, input checks and output checks, so open it before segmenting WMH."
when_to_use: "Example requests: segment WMH from FLAIR and T1w; run a pre-trained nnU-Net WMH model; BIANCA training and thresholding; WMH volume and periventricular/deep split; WMH QC report."
---

# wmh-segmentation

Tested WMH segmentation knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Canonical steps
```bash
set -euo pipefail
# --- LST-LPA ---
W=work/sub01; mkdir -p $W
gunzip -c flair.nii.gz > $W/flair.nii          # LST needs uncompressed .nii, writes next to input
gunzip -c t1.nii.gz    > $W/t1.nii            # optional reference
matlab -batch "addpath('/path/spm12'); spm('defaults','fmri'); spm_jobman('initcfg'); \
  ps_LST_lpa({'$W/flair.nii'}, {'$W/t1.nii'}, 0)"   # 3rd arg: HTML report off (0) / on (1); check help ps_LST_lpa
# outputs in $W: mflair.nii (bias-corrected FLAIR), ples_lpa_mflair.nii (probability), LST_lpa_mflair.mat
# volume: threshold 0.5 in Python (or ps_LST_tlv)
python3 - <<'EOF'
import nibabel as nib, numpy as np
p = nib.load('work/sub01/ples_lpa_mflair.nii'); d = p.get_fdata()
m = (d > 0.5).astype(np.uint8)
print(m.sum() * np.prod(p.header.get_zooms()[:3]) / 1000, 'mL')
nib.save(nib.Nifti1Image(m, p.affine), 'work/sub01/sub-01_label-WMH_mask.nii.gz')
EOF
# --- LST-AI ---
lst --t1 t1.nii.gz --flair flair.nii.gz --output lstai/sub01 --temp tmp/sub01 --device cpu
# add --stripped if inputs are already skull-stripped; --probability_map to keep soft outputs (check lst --help)
```
- LGA variant: `ps_LST_lga({'t1.nii'}, {'flair.nii'}, 0.3)` (kappa); binarise `ples_lga_0.3_rmflair.nii`.
- Longitudinal: `ps_LST_longitudinal` on per-visit LPA/LGA maps of the same subject.

## Outputs and validation
- LPA: probability map in FLAIR space (`ples_lpa_m*.nii`), HTML report (`report_LST_lpa_m*.html`) when enabled; LST-AI: binary FLAIR-space lesion mask plus location-annotated mask (periventricular, juxtacortical, subcortical, infratentorial); filenames vary by release, record them.
- BIDS derivatives: `sub-01_label-WMH_probseg.nii.gz`, `sub-01_label-WMH_mask.nii.gz` (LST-AI: also `_desc-annotated_dseg.nii.gz` with a label TSV), `dataset_description.json` (SPM + LST version / LST-AI version and weights).
- CSV in mL per subject; JSON log: threshold (0.5), kappa (LGA), versions; PNG overlays.
- Checks: mask binary; grid equals native FLAIR (LPA output is in FLAIR space; confirm LST-AI space); volume vs Fazekas; cortical/septal FP rate at low load.

## nnU-Net WMH models: canonical steps
```bash
set -euo pipefail
export nnUNet_raw=$PWD/nnUNet_raw nnUNet_preprocessed=$PWD/nnUNet_pre nnUNet_results=$PWD/nnUNet_results
# 0. once: install weights (zip exported with nnUNetv2_export_model_to_zip)
nnUNetv2_install_pretrained_model_from_zip wmh_model.zip
# 1. read the model's plans.json / dataset.json: channel order, spacing, whether inputs were skull-stripped,
#    bias-corrected, registered to T1/MNI. Reproduce that preprocessing exactly.
N4BiasFieldCorrection -d 3 -i flair.nii.gz -o flair_n4.nii.gz
mri_synthstrip -i flair_n4.nii.gz -o flair_brain.nii.gz -m flair_mask.nii.gz
flirt -in t1.nii.gz -ref flair_brain.nii.gz -dof 6 -cost normmi -omat t1_2_flair.mat -out t1_in_flair.nii.gz
# (if the model expects MNI: flirt/antsRegistration to the template, keep the matrix for step 4)
# 2. channel naming: one folder, same case id, _0000 = channel 0, _0001 = channel 1
mkdir -p in out
cp flair_brain.nii.gz in/sub01_0000.nii.gz
fslmaths t1_in_flair.nii.gz -mas flair_mask.nii.gz in/sub01_0001.nii.gz
# 3. predict (dataset id, configuration, folds as trained)
nnUNetv2_predict -i in -o out -d 501 -c 3d_fullres -f 0 1 2 3 4 --save_probabilities -device cuda
# 4. back to native space if step 1 used a template space (nearest for labels)
#    flirt -in out/sub01.nii.gz -ref flair.nii.gz -applyxfm -init mni_2_flair.mat -interp nearestneighbour -out wmh_native.nii.gz
```

## More commands and options
- MARS-WMH (nnU-Net, FLAIR + T1w, packaged model; no manual channel naming): image `ghcr.io/miac-research/wmh-nnunet` (pin a tag, build the `.sif` once).
```bash
mkdir -p wmh/sub01 && cp flair.nii.gz wmh/sub01/FLAIR.nii.gz && cp t1.nii.gz wmh/sub01/T1w.nii.gz
apptainer run --nv -B $PWD/wmh/sub01:/data wmh-nnunet.sif --flair /data/FLAIR.nii.gz --t1 /data/T1w.nii.gz
# Docker: docker run --rm --gpus all -v $PWD/wmh/sub01:/data <image> --flair ... --t1 ...
# already co-registered inputs: add --skipRegistration; CPU: drop --nv / --gpus (slow)
ls -l wmh/sub01                                   # output name not fixed: record it
```
- Inputs: NIfTI only (dcm2niix first); FLAIR ideally ~1 mm isotropic, T1w without contrast. The T1w is registered to FLAIR internally; the mask comes back on the input FLAIR grid.
- GPU with >= 8 GB memory, ~5-15 min per case; the first pull is several GB.
- One working folder per subject so outputs never mix; bind a folder you own instead of `chmod 777`; no sudo installs on shared clusters (use `--nv`).
- Check: mask values {0,1}, shape and affine equal to FLAIR, volume in mL, overlay PNG.

## Lessons from UnifiedNeuroPrep runs
- File named T1w/FLAIR holds something else (2D FLAIR stored as T1w, scanner reformat, slab, localizer) -> inspect
  headers and images, leave it out before segmentation.
- Several T1w/FLAIR candidates in a visit -> choose by a recorded rule (smallest voxel volume, then larger field of
  view, then name; never 4D or unreadable images) and list the choice for review.
- 2D FLAIR (slices > ~2 mm) or T1w voxels > 1.5 mm -> process with a review note, do not drop.
- FLAIR visit without a same-visit T1w -> do not borrow another visit's T1w by default; record as skipped.
- Header voxel size far from sidecar slice thickness (head extent > 250 mm) -> ERROR until a header-fixed working copy
  exists; rerun from that copy.
- Scaled intensities mostly negative (missing `scl_inter`) -> repair a copy, rerun even "successful" outputs.
- qform/sform missing or anatomy turned 90 degrees with valid codes -> decide left-right only against a trusted
  image of the same subject; fix a copy, never the raw file.
- Truncated `.nii.gz` -> `gzip -t` before costly runs; inventory must find `.nii` as well as `.nii.gz`.
- Byte-identical copies across visits/subjects -> detect by content hash; keep the earlier one, record the copy as
  left out with its reason.
- Inputs change after a run starts -> freeze the input view; changed inputs need a fresh run and refreshed QC.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `flair-wmh` skill.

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

The FLAIR route of the UnifiedNeuroPrep repository runs LST-AI with a repeatable registration, the input choice per visit, WMH QC and the optional regional stage:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml        # input choice per visit
./run.sh run project.toml
./run.sh qc project.toml
```

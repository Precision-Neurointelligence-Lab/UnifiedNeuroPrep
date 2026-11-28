---
name: hcp-pipelines
description: "This skill should be used for ANY HCP Pipelines task: PreFreeSurfer, FreeSurfer, PostFreeSurfer, fMRIVolume, fMRISurface, ICA-FIX, MSMAll, DiffusionPreprocessing, probtrackx in HCP space, grayordinates / CIFTI (.dtseries.nii), gradient distortion coefficients, required inputs and outputs. It contains the stage order, required inputs per stage and output checks, so open it before writing HCP pipeline commands."
when_to_use: "Example requests: run the HCP structural pipeline; fMRIVolume or fMRISurface processing; MSMAll registration; HCP diffusion preprocessing and probtrackx; full HCP multimodal processing."
---

# hcp-pipelines

Tested HCP Pipelines knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Canonical steps
```bash
set -euo pipefail
S=/data/hcp; SUB=100307; U=$S/$SUB/unprocessed/3T/Diffusion
# prerequisites: PreFreeSurfer, FreeSurfer, PostFreeSurfer finished ($S/$SUB/T1w, T1w/$SUB, MNINonLinear)
POS=$U/${SUB}_3T_DWI_dir95_RL.nii.gz@$U/${SUB}_3T_DWI_dir96_RL.nii.gz@$U/${SUB}_3T_DWI_dir97_RL.nii.gz
NEG=$U/${SUB}_3T_DWI_dir95_LR.nii.gz@$U/${SUB}_3T_DWI_dir96_LR.nii.gz@$U/${SUB}_3T_DWI_dir97_LR.nii.gz
$HCPPIPEDIR/DiffusionPreprocessing/DiffPreprocPipeline.sh \
  --path=$S --subject=$SUB --PEdir=1 --posData=$POS --negData=$NEG \
  --echospacing=0.78 --gdcoeffs=$HCPPIPEDIR_Config/coeff_SC72C_Skyra.grad \
  --dof=6 --combine-data-flag=1 [--extra-eddy-arg=--repol]
#   PEdir 1 = RL/LR, 2 = AP/PA; echospacing in ms; --gdcoeffs=NONE without the vendor file
#   each .nii.gz needs .bval/.bvec with the same stem
D=$S/$SUB/T1w/Diffusion
test "$(fslval $D/data dim4)" -eq "$(wc -w < $D/bvals)"
# bedpostx with gradient nonlinearity
bedpostx_gpu $D -n 3 -model 2 -g          # CPU: bedpostx $D -n 3 -model 2 -g
# probtrackx2, seed in T1w/ACPC space (same space as data: no xfm)
probtrackx2 -s $D.bedpostX/merged -m $D.bedpostX/nodif_brain_mask -x seed_acpc.nii.gz \
  -l --onewaycondition --opd -P 5000 --forcedir --dir=$S/$SUB/ptx_acpc
# probtrackx2, seed in MNI space
probtrackx2 -s $D.bedpostX/merged -m $D.bedpostX/nodif_brain_mask -x seed_MNI2mm.nii.gz \
  --xfm=$S/$SUB/MNINonLinear/xfms/standard2acpc_dc.nii.gz \
  --invxfm=$S/$SUB/MNINonLinear/xfms/acpc_dc2standard.nii.gz \
  --seedref=$FSLDIR/data/standard/MNI152_T1_2mm_brain.nii.gz \
  -l --onewaycondition --opd -P 5000 --forcedir --dir=$S/$SUB/ptx_mni
```

## Outputs and validation
- `$SUB/Diffusion/`: `rawdata/`, `topup/`, `eddy/` (eddy outputs incl. movement rms, outlier report), `data/`, `reg/` (diffusion-to-T1w bbregister).
- `$SUB/T1w/Diffusion/`: `data.nii.gz` (1.25 mm ACPC for HCP-YA; 288 volumes after combining 3 x 90 + 18 b0), `bvals`, `bvecs` (rotated), `nodif_brain_mask.nii.gz`, `grad_dev.nii.gz` (9 volumes), `eddylogs/`.
- Checks: dims match T1w grid resampled to diffusion resolution; volumes = bvals = bvecs columns; grad_dev 9 volumes; mask overlays T1w brain; eddy QC (`eddy_quad`) if run.
- bedpostx: `data.bedpostX/merged_{th,ph,f}{1..3}samples.nii.gz`, `dyads1.nii.gz`, `mean_f1samples`; `bedpostx_datacheck` before; no errors in `logs/`.
- probtrackx2: `fdt_paths.nii.gz`, `waytotal` > 0 (MNI seeds: output in seed space); normalise `fdt_paths / waytotal`.

## More commands and options
- Setup: `source $HCPPIPEDIR/Examples/Scripts/SetUpHCPPipeline.sh` (defines `HCPPIPEDIR_Templates`, `HCPPIPEDIR_Config`, `CARET7DIR`); needs FSL, the FreeSurfer version the release expects, Connectome Workbench (`wb_command`), MSM (MSMSulc/MSMAll), FIX with MATLAB/MCR or Octave. Per-stage templates: `Examples/Scripts/*PipelineBatch.sh`. Flag names drift between releases: confirm with `<script> --help`. Plan 20-100 GB and >= 32 GB RAM per subject.
- Order: PreFreeSurfer -> FreeSurfer -> PostFreeSurfer -> fMRIVolume -> fMRISurface -> ICA-FIX -> MSMAll -> DeDriftAndResample; DiffusionPreprocessing needs PostFreeSurfer only.
- Inputs: T1w + T2w of one visit (several repeats joined with `@`), readout dwell times for readout distortion correction, a spin-echo field-map pair (or `NONE`); per BOLD run the series, its SBRef (`--fmriscout`, else `NONE`) and SE field maps. No T2w -> `--processing-mode=LegacyStyleData --t2=NONE` (reduced outputs, say so).
- Write every flag in full: never `...` in a command (not runnable). `$S` (StudyFolder) = the task's output folder, so all stage outputs land there; FreeSurferPipeline writes to `$S/$SUB/T1w/$SUB` by design, say so.
- Staging from BIDS: symlink into `$S/$SUB/unprocessed/3T/<scan>/` with HCP names; keep the BIDS -> HCP map in a table.
```bash
$HCPPIPEDIR/PreFreeSurfer/PreFreeSurferPipeline.sh --path=$S --subject=$SUB --t1=$T1 --t2=$T2 \
  --t1template=$HCPPIPEDIR_Templates/MNI152_T1_0.7mm.nii.gz \
  --t1templatebrain=$HCPPIPEDIR_Templates/MNI152_T1_0.7mm_brain.nii.gz \
  --t1template2mm=$HCPPIPEDIR_Templates/MNI152_T1_2mm.nii.gz \
  --t2template=$HCPPIPEDIR_Templates/MNI152_T2_0.7mm.nii.gz \
  --t2templatebrain=$HCPPIPEDIR_Templates/MNI152_T2_0.7mm_brain.nii.gz \
  --t2template2mm=$HCPPIPEDIR_Templates/MNI152_T2_2mm.nii.gz \
  --templatemask=$HCPPIPEDIR_Templates/MNI152_T1_0.7mm_brain_mask.nii.gz \
  --template2mmmask=$HCPPIPEDIR_Templates/MNI152_T1_2mm_brain_mask_dil.nii.gz \
  --t1samplespacing=$T1_DWELL --t2samplespacing=$T2_DWELL --unwarpdir=z \
  --seechospacing=$SE_ESP --seunwarpdir=y \
  --fnirtconfig=$HCPPIPEDIR_Config/T1_2_MNI152_2mm.cnf --brainsize=150 \
  --avgrdcmethod=TOPUP --SEPhaseNeg=$SE_neg --SEPhasePos=$SE_pos --topupconfig=$HCPPIPEDIR_Config/b02b0.cnf \
  --gdcoeffs=NONE                  # templates (0.7/0.8/1 mm) match the T1w resolution
$HCPPIPEDIR/FreeSurfer/FreeSurferPipeline.sh --subject=$SUB --subjectDIR=$S/$SUB/T1w \
  --t1=$S/$SUB/T1w/T1w_acpc_dc_restore.nii.gz --t1brain=$S/$SUB/T1w/T1w_acpc_dc_restore_brain.nii.gz \
  --t2=$S/$SUB/T1w/T2w_acpc_dc_restore.nii.gz
$HCPPIPEDIR/PostFreeSurfer/PostFreeSurferPipeline.sh --path=$S --subject=$SUB \
  --surfatlasdir=$HCPPIPEDIR_Templates/standard_mesh_atlases --grayordinatesdir=$HCPPIPEDIR_Templates/91282_Greyordinates \
  --grayordinatesres=2 --hiresmesh=164 --lowresmesh=32 --regname=MSMSulc \
  --subcortgraylabels=$HCPPIPEDIR_Config/FreeSurferSubcorticalLabelTableLut.txt \
  --freesurferlabels=$HCPPIPEDIR_Config/FreeSurferAllLut.txt \
  --refmyelinmaps=$HCPPIPEDIR_Templates/standard_mesh_atlases/Conte69.MyelinMap_BC.164k_fs_LR.dscalar.nii
$HCPPIPEDIR/fMRIVolume/GenericfMRIVolumeProcessingPipeline.sh --path=$S --subject=$SUB --fmriname=$R \
  --fmritcs=$BOLD --fmriscout=$SBREF --SEPhaseNeg=$SE_neg --SEPhasePos=$SE_pos --dcmethod=TOPUP \
  --echospacing=0.00058 --unwarpdir=$PEDIR --fmrires=2 --topupconfig=$HCPPIPEDIR_Config/b02b0.cnf \
  --biascorrection=SEBASED --gdcoeffs=NONE            # echo spacing in SECONDS here (ms in DiffPreproc)
$HCPPIPEDIR/fMRISurface/GenericfMRISurfaceProcessingPipeline.sh --path=$S --subject=$SUB --fmriname=$R \
  --lowresmesh=32 --fmrires=2 --smoothingFWHM=2 --grayordinatesres=2 --regname=MSMSulc
```
- `--unwarpdir`/`--seunwarpdir`: phase-encode axis with sign (`x`, `x-`, `y`, `y-`) taken from the JSON; a wrong sign doubles the distortion. No field maps: `--dcmethod=NONE`, noted as no SDC.
- ICA-FIX (HCP Pipelines >= 4): `$HCPPIPEDIR/ICAFIX/hcp_fix $S/$SUB/MNINonLinear/Results/$R/$R.nii.gz 2000 TRUE $FSL_FIXDIR/training_files/HCP_hp2000.RData 10` = `<4D run> <highpass> <do_motion_regression TRUE|FALSE> [<TrainingFile>] [<FixThreshold>]`; concatenated runs: `hcp_fix_multi_run <run1@run2> 2000 <concat name> TRUE <TrainingFile> 10`. Older releases lack the motion-regression argument: check `hcp_fix` usage and say which release. Outputs `<R>_hp2000_clean.nii.gz`, `<R>_Atlas_hp2000_clean.dtseries.nii`.
- MSMAll: `MSMAll/MSMAllPipeline.sh --fmri-names-list=R1@R2 --output-fmri-name=rfMRI_REST --high-pass=2000 --fmri-proc-string=_Atlas_hp2000_clean --input-registration-name=MSMSulc` plus `--path --subject --fmri-proc-string` as in `Examples/Scripts/MSMAllPipelineBatch.sh`, then `DeDriftAndResample/DeDriftAndResamplePipeline.sh` for final `*_MSMAll*` files.
- Checks: `T1w/T1w_acpc_dc_restore_brain.nii.gz`, `MNINonLinear/T1w_restore.nii.gz`, `MNINonLinear/xfms/acpc_dc2standard.nii.gz`, `MNINonLinear/fsaverage_LR32k/$SUB.{L,R}.midthickness.32k_fs_LR.surf.gii`, `$SUB.MyelinMap_BC.32k_fs_LR.dscalar.nii`; `MNINonLinear/Results/$R/${R}_Atlas.dtseries.nii` with 91282 grayordinates and the run's frame count (`wb_command -file-information`); no errors in each stage log.
- Narrow tasks (stage or organise local HCP data only): skip download and later stages; discover inputs, stage, write minimal metadata and a validation report.

## Lessons from UnifiedNeuroPrep runs
- The rows for this tool are in `references/lessons.md`; open `references/lessons-index.md` first and read only the listed lines.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `mri-preprocessing`, `dwi-preprocessing` skills.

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

UnifiedNeuroPrep does not run the HCP Pipelines. Its sMRI, fMRI and DWI routes process the BIDS version of a dataset with fMRIPrep and QSIPrep instead; use them only when the task leaves the tool open:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml
./run.sh run project.toml
```

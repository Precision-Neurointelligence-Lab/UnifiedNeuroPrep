---
name: freesurfer-tool
description: "This skill should be used for ANY FreeSurfer task, even one step: recon-all (full, resume, -parallel/-openmp, -T2pial, -FLAIRpial, -hires), FastSurfer, mri_synthseg, SAMSEG, hippocampal/thalamic modules, asegstats2table, aparcstats2table, mri_segstats, mris_anatomical_stats, mri_convert, longitudinal -base/-long. It contains tested defaults, completion checks, stats-export commands and known failure patterns, so open it before writing any FreeSurfer command."
when_to_use: "Example requests: run recon-all on a T1w; add T2 or FLAIR pial refinement; export aseg/aparc stats tables; fast subcortical segmentation; speed up with multiple cores; extract thickness for an extra atlas; longitudinal FreeSurfer."
---

# freesurfer-tool

Tested FreeSurfer knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Core recipe
```bash
export SUBJECTS_DIR=/out/freesurfer FS_LICENSE=/path/license.txt        # license is required
recon-all -s sub-01 -i T1w.nii.gz -all -parallel -openmp 4               # new subject only (-i once)
#   + -T2 T2w.nii.gz -T2pial  |  -FLAIR FLAIR.nii.gz -FLAIRpial  (3D ~1 mm only);  -hires for < 1 mm voxels
recon-all -s sub-01 -all -parallel -openmp 4                             # resume an existing subject (no -i)
asegstats2table  --subjects sub-01 --meas volume --tablefile aseg_vol.tsv
aparcstats2table --subjects sub-01 --hemi lh --parc aparc --meas thickness --tablefile lh_aparc_thk.tsv  # also area, volume; rh
mri_synthseg --i T1w.nii.gz --o synthseg.nii.gz --vol synthseg_vol.csv --robust --parc   # fast, contrast-agnostic
mri_convert $SUBJECTS_DIR/sub-01/mri/brain.mgz T1_brain.nii.gz
```
Checks: `recon-all.log` ends with "finished without error"; `stats/aseg.stats`, `stats/lh.aparc.stats` exist; eTIV plausible;
visual QC of pial/white surfaces (dura, sagittal sinus, temporal poles). Outputs: tables as TSV/CSV + a JSON log of version and flags.

## Outputs and validation
- In `$SUBJECTS_DIR/$S/`: `$S/scripts/recon-all.log` (normal end, `-noT2pial -noFLAIRpial` unless chosen), no `$S/scripts/recon-all.error` (`recon-all.done` alone is not success), `mri/aparc+aseg.mgz`, `mri/brain.mgz`, `surf/?h.white|pial`, `stats/` with 19 files (aseg, ?h.aparc, a2009s, DKTatlas, aparc.pial, BA_exvivo(.thresh), wmparc, brainvol, w-g.pct, curv).
```bash
ls $SUBJECTS_DIR/$S/stats/*.stats | wc -l            # expect >= 19
[ ! -e $SUBJECTS_DIR/$S/scripts/recon-all.error ] && grep -q "finished without error" $SUBJECTS_DIR/$S/scripts/recon-all.log
grep -vc "^#" $SUBJECTS_DIR/$S/stats/lh.$A.stats       # parcels mapped per hemisphere (~50 for 100 parcels)
python -c "import nibabel as nb; a=nb.load('T1_brain.nii.gz'); assert a.shape==(256,256,256) and a.header.get_zooms()==(1,1,1)"
```
- Tables: one row per visit, keys `subject_id`, `session_id`; compare stats numerically (writers print `911126.0` vs `911126.000000`).
- `mris_euler_number $SUBJECTS_DIR/$S/surf/lh.orig.nofix` for QC.

## Pitfalls
- Talairach failure the run ends with = data (orientation, negative intensities, neck); fix a copy, never `-notal-check`.
- Fixed seed: an identical second failure is a data limit.
- Path length > ~210 characters -> `mris_expand` buffer overflow.
- Never mix `brain.mgz`, `brainmask.mgz` and a watershed mask; never use a base template as a per-visit T1.
- Do not mix tables from other FreeSurfer versions in one trajectory.

## More commands and options
```bash
export FREESURFER_HOME=/path/to/freesurfer; source $FREESURFER_HOME/SetUpFreeSurfer.sh
recon-all -version; cat $FREESURFER_HOME/build-stamp.txt      # record both in the run JSON
# staged processing instead of -all (same subject, -i only in the first call):
recon-all -s sub-01 -i T1w.nii.gz -autorecon1                 # motion corr, Talairach, normalisation, skull strip
recon-all -s sub-01 -autorecon2 -autorecon3 -parallel -openmp 8   # WM seg, surfaces, parcellation, stats
recon-all -s sub-01 -segstats -parcstats                      # rebuild aseg / aparc stats only
# stats-only: reuse existing surfaces and annotations; do NOT add -cortparc2/-cortparc3/-wmparc/-balabels (they recompute labels).
# If stats/*.stats already exist and are newer than the surfaces, only export them (asegstats2table / aparcstats2table).
# several -i flags in one call = T1 runs of the SAME visit, motion-corrected and averaged
recon-all -s sub-01 -i T1w_run-1.nii.gz -i T1w_run-2.nii.gz -all
```
- Resources: plan >= 16 GB RAM (32 GB safer); 4-24 h per subject single-threaded, several hours less with
  `-parallel -openmp`; give Slurm jobs a generous time limit.
- License may also sit at `$FREESURFER_HOME/license.txt` instead of `$FS_LICENSE`; a missing one fails at once.
- Extra checks: `surf/?h.thickness` and `label/?h.aparc.annot` exist; `MeanThickness` in `stats/?h.aparc.stats`
  around 2-3 mm with parcels between ~1 and ~4.5 mm (outside = surface failure). Python access:
  `nibabel.freesurfer.read_morph_data('lh.thickness')`, `read_annot('lh.aparc.annot')`.
- Windows: run under WSL2 or a container.

## Lessons from UnifiedNeuroPrep runs
- No orientation codes, or valid codes but axes wrong -> Talairach failure or silent left-right swap; fix header against the same subject's trusted image, rerun every started visit; never `-notal-check`.
- Header voxel size vs sidecar slice thickness mismatch -> stretched head (eTIV doubled); header-fixed copy, rerun from scratch.
- Longitudinal -> one fMRIPrep/FreeSurfer run per visit (per-subject run averages visits).
- T2w/FLAIR at some visits -> ignore; prove from every `recon-all.log`.
- Large lesion, implant, huge ventricles, repeated identical FreeSurfer failure (fixed seed) -> review, then `--fs-no-reconall` as a recorded decision.
- Topology fix > ~6 h or first defect > 15,000 vertices -> poor T1w/WM segmentation; one longer uninterrupted retry, then review.
- `recon-all.done` after failure, exit 0 with crash files, "finished successfully" with exit 1 -> not complete; check required files.
- FreeSurfer path > ~210 characters -> `mris_expand` buffer overflow; short work dir.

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

The sMRI route of the UnifiedNeuroPrep repository runs fMRIPrep anatomy-only with FreeSurfer once per visit and exports the FreeSurfer tables, the skull-stripped T1 and atlas volumes:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml
./run.sh run project.toml
./run.sh triage project.toml      # failures grouped by known cause, with the fix
./run.sh qc project.toml
```

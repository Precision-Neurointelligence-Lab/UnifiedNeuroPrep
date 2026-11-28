---
name: mri-preprocessing
description: Structural MRI and resting-state (or one-task) fMRI preprocessing of a BIDS dataset with fMRIPrep + FreeSurfer, run once per visit, followed by atlas ROI time series and functional connectivity with nilearn, FreeSurfer feature tables, a skull-stripped T1 and MNI atlas volumes. Use when asked to preprocess, check, resume or rerun sMRI/fMRI; to run a pre-flight check of raw BIDS before fMRIPrep (TR, SliceTiming, field-map links, orientation, intensity scaling, truncated files); to decide what is still missing when some derivatives already exist (own, collaborator or release fMRIPrep, FreeSurfer, ROI/FC); to diagnose fMRIPrep / FreeSurfer failures and choose one rerun action; or to review sMRI/fMRI QC. Works with the plain tools; the optional UnifiedNeuroPrep CLI automates the same steps. Organizing results into subject/visit tables is the mri-data-organization skill; downloads and uploads are the data-transfer skill; whole-dataset QC review is the qc-review skill.
---

# MRI preprocessing: check first, process only what is missing

Every dataset goes through the same order: ask for the few locations you cannot detect, inventory, pre-flight,
configure, a small pilot, the run, QC evidence, diagnosis and reruns, packaging. The steps below use the public tools
(fMRIPrep 25.1.3 with FreeSurfer 7.3.2, nilearn, nibabel, the scripts in `scripts/`). The last section shows the
UnifiedNeuroPrep commands that automate them. Single-tool commands: the `fmriprep-tool`, `freesurfer-tool`,
`nilearn-tool`, `fsl-tool`, `afni-spm-conn`, `hcp-pipelines` and `dcm2niix-bids` skills.

Files in this skill:
- `references/fmriprep_per_visit.md`: one fMRIPrep run per visit (BIDS filter, folders, resume clean-up, collecting
  visits), default arguments, known release bugs and their fixes, completion checks.
- `references/fmri_method.md`: the FC denoising method, the 13 atlases, aCompCor naming traps, look-alike methods,
  2009c -> NLin6 conversion, storage formats, measured resources.
- `references/smri_outputs.md`: how the skull-stripped T1 is made, FreeSurfer stats files, extra surface atlases, MNI
  volumes, completion checks.
- `references/failure_signatures.md`: log message -> cause -> retry class -> fix for fMRIPrep, FreeSurfer, nipype,
  containers and Slurm.
- `references/operational-notes.md`: detailed failure patterns and fixes from real runs (before fMRIPrep, fMRIPrep
  behaviour, running at scale, failed jobs, QC patterns).
- `references/lessons-index.md` + `references/lessons.md`: the lesson rows of the shared lesson collection for this
  skill. Open the index, pick the tool or topic, and read only the listed line numbers of `references/lessons.md`
  (for example `sed -n '12p;40p' references/lessons.md`).

## Before you start: ask the user

Ask ONLY for what cannot be detected, in one short question block, and write the answers into the study's config or
run notes so that later runs never ask again:
1. **Input folder**: a BIDS root or a DICOM folder (DICOM: convert with dcm2niix into a NEW BIDS folder first; ask
   which preprocessing is wanted before converting, review the series-to-BIDS mapping, never overwrite a BIDS folder).
2. **Output folder**: outside the input tree.
3. **FreeSurfer license file**, only when sMRI, fMRI, DWI or FLAIR regional analysis will run and none is found
   (free registration: https://surfer.nmr.mgh.harvard.edu/registration.html).
4. **Container image paths**, only if this machine cannot pull images (offline cluster).

Detect, do not ask:
- subjects, sessions and modalities: list `sub-*/ses-*/{anat,func,fmap}` (or `scripts/check_dataset.py --raw-bids`);
  a subject with >= 2 sessions holding the modality is longitudinal;
- fMRI task label: the BIDS `task-` entities (`scripts/check_raw_bids.py --task-types`); ask only if several
  rest-like labels exist (e.g. `rest`, `restpre`, `restfilm`);
- container runtime: `docker info` / `apptainer --version`;
- CPU and memory: `nproc`, `/proc/meminfo`, or the current Slurm allocation (`$SLURM_JOB_ID`,
  `scontrol show job $SLURM_JOB_ID`); give the tools only what this run really has;
- Slurm: `command -v sbatch`; on a cluster run the work inside jobs (below);
- work directory: keep it short (FreeSurfer's path-length crash, below) and on fast storage.
Phenotype table (sex, age, diagnosis): use the BIDS `participants.tsv` / `sessions.tsv` when present; ask only if the
user mentions another file.

## Ground rules

- Raw BIDS, DICOM and phenotypes are read only. Repairs (JSON, headers, field-map links) go into a working copy or a
  hard-linked BIDS view where every changed file is a NEW file renamed into place (an in-place edit of a hard link
  changes the raw file too). Keep the originals and a manifest of every change.
- Never move, rename or edit inputs while jobs that read them are queued or running (nipype caches index them; see
  `references/operational-notes.md`).
- Check first, process only what is missing: reuse complete outputs whose inputs and settings match; for derivatives
  made elsewhere use `scripts/check_dataset.py` and the decision table below.
- Report blocked steps with the exact reason and log path; continue with everything else that is ready.
- Completed execution is not acceptable image quality: a researcher decides accept / rerun / exclude.
- On a shared cluster follow the site's rules: no heavy work on login nodes, every job with an explicit time limit,
  nothing server-like outside a job. Inside an allocation the allocated CPUs and memory are yours.
- Do not download raw data or start a full run without the user's explicit OK (size, time, disk).
- Lessons: before recommending any rerun, exclusion or fix, read the matching rows (lessons index above) and name the
  row you follow, or say "no earlier case".

## Workflow

1. **Inventory**: per subject and session, which T1w, BOLD (per task), field maps and sidecars exist; which
   derivatives already exist (`scripts/check_dataset.py`, below).
2. **Pre-flight** the raw BIDS: `python3 scripts/check_raw_bids.py <bids> --report <work>/preflight.tsv --task-types
   <work>/task_types.tsv` (standard library; add `--gzip-test` in a job, it reads every file). Resolve every ERROR,
   decide every WARN (table below). Inputs must be final before the first job starts.
3. **Configure** one fMRIPrep run per visit (`references/fmriprep_per_visit.md`): a BIDS filter file per visit, a
   per-visit output and work folder, and these arguments:
   ```bash
   fmriprep <bids> <out>/runs/sub-X_ses-Y participant --participant-label X \
     --bids-filter-file <out>/filters/sub-X_ses-Y.json \
     --fs-license-file <license> -w <short work>/sub-X_ses-Y \
     --nthreads <n> --omp-nthreads <n/2 when n > 4, else n> --mem-mb <MB> --skip-bids-validation \
     --task-id rest --output-spaces MNI152NLin6Asym:res-2 \
     --ignore t2w flair --no-submm-recon           # sMRI only: --anat-only instead of --task-id
   ```
   Add `--low-mem` below 16 GB. Run the container (`docker run` / `apptainer run --cleanenv`) with the BIDS folder
   read-only and the license mounted.
4. **Pilot** 1-3 sessions on new or unusual data (below), then the full run with resources measured from the pilot.
5. **FC** per run and atlas from the `MNI152NLin6Asym:res-2` BOLD with nilearn (method below,
   `references/fmri_method.md`).
6. **sMRI outputs**: FreeSurfer `brain.mgz` -> NIfTI, stats tables, extra surface atlases
   (`references/smri_outputs.md`).
7. **QC evidence**: native fMRIPrep reports plus run-level numbers (below); whole-dataset review = qc-review skill.
8. **Failures**: classify, recommend ONE action, rerun only the affected visits (below).
9. **Package** locally with checksums; never upload automatically (uploads = data-transfer skill).

On a Slurm cluster: one job (or array task) per visit, each with an explicit time limit, `--cpus-per-task=<n>` and
`--mem=<m>`, and the tool given `--nthreads <n>` and `--mem-mb` slightly below `<m>`. Measured needs: per-session
fMRIPrep with FreeSurfer and BOLD took 3-5 h (mean 4.4 h, max 12.9 h) at 8 CPUs, peak RSS ~22 GB; ask for about
2 x the longest measured task and 1.5 x the peak memory + 2 GB, not much more (oversized requests wait longer on busy
queues). Retry only failures a rerun can fix (`references/failure_signatures.md`). Never start a second run of the
same visit while one is queued or running. Do not watch the queue in a loop: check status at most about once a minute
(one `squeue --me`), never write helper scripts that call squeue, sacct or scontrol once per item (take one snapshot
per pass; clusters rate-limit accounts that do), and let helper scripts running at the same time share one cached
snapshot refreshed at most once a minute. Prefer job dependencies to polling.

## Pilot first on new or unusual data

Before the full run, process 1-3 sessions chosen to cover the risks: most T1w images, longest BOLD run, two visits of
one subject, with and without field maps, an anatomy-only session. Make a BIDS view with just those sessions and a
separate pilot output. A pilot is worth it for: hand-written or missing sidecars, new scanners or protocols, field
maps the tools have not seen in your hands, `header_tr_differs` or field-map warnings in the pre-flight. Routine
warnings (no SliceTiming, several T1w, short runs) do not need one. When the finished pilot sessions look right, start
the full run with resources measured from them (time 2 x the longest, memory 1.5 x peak + 2 GB) instead of waiting
for every pilot session.
Pilot checks, all derived from the raw sidecars: volume count and TR per run, slice-timing correction applied when
SliceTiming exists, SDC applied when a linked field map exists (and the field-map range plausible), phase-encoding
direction in the fMRIPrep summary matching `PhaseEncodingDirection`, BBR not fallen back, BOLD/T1w mask overlap, the
number of T1w fMRIPrep used vs the T1w the BIDS view selects, ROI/FC rows per run.

## Pre-flight: resolve every ERROR, decide every WARN

`scripts/check_raw_bids.py` lists every code in its header; the most important ones:

| Finding | Action |
| --- | --- |
| `no_tr`, `tr_invalid`, `header_tr_differs` | decide the true TR (protocol, volumes x TR = scan length, other sessions of the subject); a dataset-level `task-rest_bold.json` may supply it; ask when sources disagree |
| `no_slicetiming` | accept "no slice-timing correction" for the affected runs and report it; never invent values |
| `slicetiming_length/range/invalid` | repair from the same protocol only (same acquisition, slice count, TR, and the valid runs agree); keep originals |
| `run_too_short` (< 34 volumes), `too_few_slices` | leave the run out with a recorded reason; the session's other runs continue |
| `near_min_volumes` (34-39) | after non-steady-state removal fewer than 34 may remain: plan to leave the run out |
| `no_orientation` | determine orientation (left-right only against a same-subject image with a valid header), write header-fixed copies, or leave out; never guess. A header with valid codes but the WRONG orientation passes the pre-flight: on a Talairach failure look at the T1w in RAS display, screen with `scripts/orientation_screen.py`, fix with `scripts/fix_t1w_orientation.py` |
| `voxel_size_vs_sidecar` (ERROR), `sidecar_slice_mismatch`, `voxel_smaller_than_sidecar`, `fov_too_large` | measure the head on a picture; when the header is wrong write a header-fixed copy (voxel data unchanged) in the working view and rerun from scratch without reusing FreeSurfer made from the stretched image; when the sidecar is wrong note it; or leave the image out |
| `negative_intensity` | missing intercept: `scripts/fix_nifti_intercept.py --from-preflight <report> --apply` on the working copy, then rerun any session that already ran |
| `fmap_not_linked`, `intendedfor_missing_target` | repair `IntendedFor` in the working view; harmless only when the named run was deliberately not downloaded |
| `duplicate_run`, `duplicate_scan_session`, `duplicate_session` (WARN) | one scan stored twice in the dataset (same voxel data; checked over all runs, sessions and subjects, `--dup-actions` lists every hit): keep the earlier run and leave the copy out automatically - a BIDS filter `"bold": {"run": [kept runs]}` for that session, raw data unchanged; a session whose every BOLD is a copy is left out. Repoint field maps whose `IntendedFor` names only the copy. A left-out copy must also be absent from FD, FC and QC tables |
| `duplicate_scan_subject`, `duplicate_t1w_session`, `duplicate_run_unfilterable` (ERROR) | the same scan under two subjects, one T1w in two sessions with different BOLD, or a copy no run filter can leave out: never guess whose scan it is; a person writes the decisions table (`--dup-decisions`: file, decision exclude/keep, reason, decided_by, date) or a working view without the copy, then the pre-flight runs again. `duplicate_t1w_run` and `duplicate_not_read` are notes |
| `fmap_same_pe_as_bold` (WARN) | the linked PEPOLAR estimator has one phase-encoding direction only (a single EPI with the BOLD's own PE, or an AP/PA pair whose sidecars carry the same PE): fMRIPrep runs without SDC and says nothing. Decide before submitting: unlink the field map in the working view and record "no distortion correction"; in a longitudinal dataset decide for the subject's other sessions too. Never guess the polarity from the `dir-` label |
| `fmap_cross_session` (ERROR) | one `B0FieldIdentifier` is carried by files of several sessions of the subject (one value for every session, or set in a dataset- / subject-level sidecar): sdcflows builds ONE field map from all those sessions' images (other days, other scanners) and applies it without a message. Give each session its own identifier in the working view (e.g. `<id>_ses<label>` in field-map and BOLD sidecars, originals kept), or unlink and run without SDC |
| `fmap_intendedfor_ignored` (ERROR) | a BOLD linked only by `IntendedFor` while other files of the subject carry a `B0FieldIdentifier` (sdcflows then builds only identifier estimators), or the `IntendedFor` is a `bids::` URI without `B0FieldSource`: no SDC without a message. Link the subject's field maps one way (`B0FieldSource` with one identifier per session, or `IntendedFor` with subject-relative paths). A field map moved out to unlink it must leave the BIDS folder: fMRIPrep indexes every file |
| `sdc_plan` (WARN / INFO, dataset level), `no_sdc_by_plan` (INFO per visit), `sdc_plan_changed` (ERROR) | the per-site SDC plan (`<output>/fmri/sdc_plan.tsv`, notice `sdc_plan_notice.md`): SDC wherever the data allow; a subject with a visit without a usable field map runs ALL its visits without SDC (`subject_mixed`); a whole site without SDC only when a person sets `[fmri].sdc_site_nosdc` (the notice RECOMMENDS it from `sdc_max_fraction` = 0.50 of a mixed site's visits without a full source); `sdc_mixed = "keep"` / `sdc_keep_sites` keep mixed sites without the subject rule. Read the WARNING block and decide BEFORE processing starts (the plan is replaced while no visit has a run record, kept afterwards). `sdc_plan_changed`: new visits would change a site's decision or a planned visit's SDC; the route stops until a person deletes the plan and reruns the affected visits, or accepts the code to keep the plan |
| `same_acquisition` | same SeriesNumber and AcquisitionTime, different data: look at both |
| `json_invalid` | write a valid copy into the working view |
| `task_type_unclear` | ask; record rest / task / exclude with `source=person` in the task-types table |
| `t2w_would_be_used`, `flair_would_be_used` | keep `--ignore t2w flair` (T2w/FLAIR present at only some visits changes surfaces) |
| `multiple_t1w` | all T1w of a session are averaged by fMRIPrep; decide whether that is wanted |
| `.nii` (uncompressed) inputs | some tools look for `.nii.gz` only; check both extensions are found |
Rerun the pre-flight after every fix. A visit with an ERROR is left out (with its reason) while the others run; only a
dataset-level ERROR or a duplicate ERROR (`duplicate_scan_subject`, `duplicate_t1w_session`,
`duplicate_run_unfilterable`) blocks the whole step. `fmap_cross_session` and `fmap_intendedfor_ignored` are
checked per BOLD of a subject with session folders, also in sessions without `fmap/`; `B0FieldIdentifier` is read with
BIDS inheritance (dataset- and subject-level sidecars count).
Process a visit despite a finding only after a person inspected it.

## What already exists: decide per session

Run `python3 scripts/check_dataset.py --raw-bids <bids> --fmriprep <deriv> --freesurfer <dirs> --roi-dir <fc> ...`
(file names only, seconds) and open any delivered result before counting it as "exists" (shape, labels, atlas, ROI
order, time x ROI axis, subject/session/run identity).

| Session has | fMRI | sMRI |
| --- | --- | --- |
| ROI/FC for all wanted atlases, made with the same method | skip | - |
| fMRIPrep BOLD in the atlas space at 2 mm + confounds, no ROI/FC | FC step only (see below) | - |
| fMRIPrep BOLD only in MNI152NLin2009cAsym | convert (see below) or rerun | - |
| fMRIPrep BOLD only in native/T1w space or another template | rerun fMRIPrep | - |
| raw BOLD only | run fMRIPrep + FC | from the same run |
| FreeSurfer per session, really finished | - | export T1 / tables only |
| fMRIPrep anatomy without FreeSurfer (`--fs-no-reconall`) | - | preferred: rerun with FreeSurfer; fallback only on request: `scripts/t1_from_fmriprep.py` (no thickness/area/aseg) |
| one FreeSurfer per subject (visits averaged) | - | rerun per visit for trajectories |
| no BOLD anywhere | report missing; do not download or preprocess unless asked | |
"Really finished" FreeSurfer: no `recon-all.error` in the subject's `scripts` folder, a normal done summary in `recon-all.log`, `aparc+aseg.mgz`
and the expected stats files (19 with BA_exvivo). `recon-all.done` alone is not success: FreeSurfer writes it on failure
too, and earlier recon-all calls inside fMRIPrep leave one behind.
Tables shipped with a dataset (other FreeSurfer versions, e.g. 5.3 or 6.0) stay as delivered: never mix them with your
FreeSurfer 7.x values in one trajectory.

## Anatomy rules

- **One anatomy per visit.** fMRIPrep run once per subject averages the T1w of ALL visits into one template, which
  removes within-person change. Run fMRIPrep once per visit (a BIDS filter selects that session), so every visit gets
  its own anatomy and FreeSurfer subject (`sub-X_ses-Y` after collection); this works with fMRIPrep 25.1.3, which has
  no `--subject-anatomical-reference`. Do not switch to one run per subject for longitudinal data. Averaging several
  T1w of the SAME session is acceptable. Details: `references/fmriprep_per_visit.md`.
- **T1w only.** Keep `--ignore t2w flair`: T2w/FLAIR available at only some visits or datasets would put artificial
  changes into thickness trajectories. Prove it from the outputs: every `recon-all.log` must show `-noT2pial
  -noFLAIRpial` and no `-T2`/`-FLAIR` input (task logs alone are not enough).
- **Never reuse FreeSurfer from another run** whose T1w input you cannot prove is the session's own image (an older
  run may have averaged visits); rerun recon-all instead.
- **One fMRIPrep version per dataset.** Between 23.1.x and 25.1.x (same FreeSurfer 7.3.2) measured differences were
  small but real: brain-mask Dice 0.99, DK thickness |diff| ~1.3 % (region-wise r ~0.996), area and gray volume ~2 %,
  whole-brain volumes < 0.7 %, but hippocampus +-3 %, amygdala up to 5.6 %, thalamus up to 4.8 %. Keep one version
  within a dataset's trajectories; across datasets treat it as an offset and say so. To add sessions to an existing
  dataset, use its version and the settings in its `fmriprep.toml`.
- Old fMRIPrep 23.1.x with current TemplateFlow can log "fMRIPrep finished successfully!" and exit 1 without
  `desc-aseg_dseg.tsv`: not complete.

## fMRIPrep output made elsewhere

Never point the FC step at someone else's folder unchecked. First `python3 scripts/check_inputs.py <their fmriprep>
--atlas-dir <atlases>` (space, grid, TR header vs JSON, confounds rows = volumes), then read: fMRIPrep version
(`dataset_description.json`, the HTML report), output spaces per run, confounds generation (see
`references/fmri_method.md`), brain masks, whether anatomy and FreeSurfer exist per session, CIFTI-only or
`--level minimal` outputs (no preprocessed BOLD), and whether the anatomy was a template ("pseudo-anatomy").
Then one of:
- **FC only**: BOLD already in the atlas space at 2 mm -> extract FC with the same denoising (keep their version in the
  report).
- **Convert**: only MNI152NLin2009cAsym -> resample to MNI152NLin6Asym with a validated 2009c->NLin6 transform, then FC.
  The TemplateFlow `tpl-MNI152NLin6Asym_from-MNI152NLin2009cAsym` transform was found wrong in that direction: validate
  any transform on a few runs against direct NLin6 outputs. Measured FC agreement after a validated conversion: r
  0.985-0.989 (Schaefer100 family, AAL116), 0.96-0.98 (Schaefer200-400, Shen268, AAL3v1), 0.94 (Gordon333), 0.86-0.87
  (Power264); report the extra interpolation.
- **Rerun**: only native/T1w or other templates/resolutions -> run fMRIPrep from raw.
- **Blocked**: only ROI time series, no confounds, CIFTI only -> tell the user what to ask the data owner for: per run
  `*_desc-preproc_bold.nii.gz`, `*_desc-brain_mask.nii.gz`, `*_desc-confounds_timeseries.tsv` + JSON sidecars.
Never import an anatomy averaged across sessions (check `fmriprep.toml` / the layout session count).

## fMRI FC (method summary)

fMRIPrep `MNI152NLin6Asym:res-2` BOLD -> drop leading non-steady-state volumes -> regress 21 confounds (`csf`,
`white_matter`, `framewise_displacement`, `t_comp_cor_00-02`, `a_comp_cor_00-05`, `cosine00-02`, 6 motion) -> linear
detrend -> Butterworth band-pass 0.01-0.1 Hz with the sidecar TR -> z-score per ROI -> mean per atlas label ->
Pearson FC, diagonal 0, no Fisher z, no GSR, no scrubbing, no smoothing. All of this in ONE nilearn
`NiftiLabelsMasker` call per run and atlas, so the confounds are filtered together with the data (filtering or
z-scoring raw ROI signals afterwards is not equivalent). An ROI without usable signal gives a missing (NaN) row and
column, never zeros. Record the settings in a `denoise_settings.json` next to each output. Recipe, atlas table,
version traps and look-alike scripts that are not this method: `references/fmri_method.md`.

Runs are never merged by default: each run keeps its own ROI series and FC with run_id, volumes, TR and mean FD.
Merging (which runs, motion threshold, runs with different acquisitions or TR, matched length across datasets) is an
analysis decision for the researcher; once decided, `scripts/merge_runs_fc.py` concatenates the z-scored runs and
recomputes FC, with a manifest of runs used and excluded. Never concatenate runs with different TR.

Another task label is processed the same way (`--task-id <label>`); BOLD of other tasks is not processed and no task
model (GLM) is fitted.

## sMRI outputs

The skull-stripped T1 is FreeSurfer's `brain.mgz` exported to NIfTI without resampling
(`scripts/convert_brainmask.py --name brain`). Region tables come from FreeSurfer `stats/`; atlases recon-all does not
compute (Schaefer2018 surface parcels or any fsaverage annotation) come from the existing subject dir with
`scripts/annot_stats.sh`, no rerun. fMRIPrep's MNI152NLin6Asym T1w, GM probability map and native-to-MNI transform
give Jacobian-weighted atlas volumes. How these images are made, which table holds what, and checks:
`references/smri_outputs.md`. For an anatomy-only study run fMRIPrep with `--anat-only` per visit.

## QC evidence

Per visit keep the native fMRIPrep report and, per run: confounds rows = BOLD volumes, mean / max FD and DVARS,
brain-mask tSNR, BOLD/T1w mask Dice with anatomical coverage and relative mask size (an oversized BOLD mask that still
covers the brain is not a misregistration), BOLD-reference / T1w edge correlation (alignment score), SDC alignment
when field maps were used, T1w intensity measures (failed bias correction), FC matrix shape, labels, symmetry, range
and no-signal regions. Per sMRI visit: FreeSurfer vs fMRIPrep brain-mask Dice and volume ratio, MNI Jacobian maximum
and extreme share. For a whole finished dataset (worksheet, picture budget, recorded verdicts, array checks) follow
the qc-review skill. In short:
1. Numbers first: count flags per rule across sessions. If one rule flags most sessions, inspect the rule or its input
   table before looking at images (a misfiring rule, not a bad dataset).
2. Validity rules (crash, missing output, wrong orientation) hold for every dataset. Number thresholds (outliers) are
   recalibrated once on the first dataset of a new kind (aging, clinical, children, multiband, partial field of view)
   or when one flags more than ~10 % of a dataset; a flag needs a dataset outlier AND an anatomical floor.
3. Picture budget: a few dozen figures per dataset at most. View only outliers plus a few typical cases; for
   motion-only flags, sample ~20 stratified by mean/max FD first. Registration fallback whose white-matter border does
   not follow the EPI -> rerun that session with `--bold2anat-init header` added to the default arguments (a
   one-session BIDS view), reusing that session's own FreeSurfer.
4. Record which conclusions come from images and which from numbers, cite every viewed path, and record every
   decision (who, when, evidence). Never exclude on your own; processed data are never deleted from the package.
Before sending images to an API model, tell the user it may cost many tokens and needs their explicit selection.

## Failures and reruns

Classify every failed visit by its log message first (`references/failure_signatures.md`): each known message has a
cause, a retry class and a fix.
- `retry`, `retry-clean` (drop the visit's work folder first), `retry-with-more-memory` (1.5 x), `retry-with-more-time`
  (2 x): rerun-fixable; retry up to 3 times automatically.
- `do-not-retry-data-problem`, `user-decision`: leave the visit out with the cause and the fix until the cause is
  fixed; then rerun only those visits.
- No known message: read the task log and the crash file (`<out>/sub-X/log/<run>/crash-*.txt`) and say "no earlier
  case". When you solve a new kind of failure with a recognisable message, write it down as a new lesson.
Read the matching lesson rows and `references/operational-notes.md` before recommending any rerun, exclusion or fix;
name the lesson you follow. Recommend ONE action with the evidence and the command, not a list of options.
- Exclude only for data-caused failures (truncated/empty file, < 34 volumes, a BOLD reference that blows up, a
  FreeSurfer topology failure on a bad T1w -> needs review). Timeouts, slow nodes, preemption, hangs and OOM are
  infrastructure: fix resources or cache and retry until done. Write the cause category next to every exclusion.
- A session failing because of one run: process the good runs, record the failed run (sub, ses, run, reason,
  evidence, date, decided by), decide on it later. Never move or rename the run's files to leave it out; use a BIDS
  view without it.
- Before cleaning a failed session, salvage complete valid runs from earlier attempts.
- Before resuming an interrupted visit, remove what recon-all would refuse or trust by mistake
  (`references/fmriprep_per_visit.md`); a visit whose inputs changed restarts from an empty run folder.
- Before resuming or packaging a run that was preempted or requeued, run `scripts/check_partial_files.py` over its
  outputs (not `sourcedata/`): fMRIPrep >= 24 reuses the transforms and surfaces it finds, so a file cut short is
  trusted or delivered. A broken file = remove it (`--remove`) and rerun the visit.
- Keep one processing report per dataset that opens with "what you still have to check" (needs-review sessions,
  open decisions) and a plain-language log of what was done to the data.

## Scripts (`scripts/`)

| Script | Purpose | Needs |
| --- | --- | --- |
| `check_raw_bids.py` | raw BIDS pre-flight (codes above) | stdlib; `task_types.py`, `nifti_intensity.py`, `nifti_geometry.py`, `duplicate_runs.py` |
| `task_types.py` | rest / task / exclude / unclear per task label | stdlib |
| `nifti_intensity.py`, `fix_nifti_intercept.py` | detect / repair a missing intensity intercept (working copy only) | stdlib |
| `orientation_screen.py`, `fix_t1w_orientation.py` | screen a study for headers whose orientation does not match the anatomy; fix one T1w against the same subject's correct T1w (header-fixed copy, voxel data unchanged) | nibabel, numpy, scipy; ANTs for the fix |
| `nifti_geometry.py` | header voxel size vs sidecar SliceThickness / SpacingBetweenSlices (stretched-head check) | stdlib |
| `duplicate_runs.py` | one scan stored twice over the whole dataset (runs, sessions, subjects): header + first 4 MB + full bytes, digest cache, decisions table, leave-out rules | stdlib |
| `check_dataset.py` | which sessions already have fMRIPrep, FreeSurfer, ROI/FC, T1, tables | stdlib |
| `check_partial_files.py` | files cut short by a kill (`.h5` end of file, `.gz`/`.mgz` stream, `.nii` size, `.gii` XML, `.json`); `--remove` deletes them | stdlib |
| `check_inputs.py` | fMRIPrep outputs before FC: space, grid, TR, confounds, gzip | nibabel, numpy |
| `merge_runs_fc.py` | merge runs per session once a rule is decided | numpy, pandas, scipy |
| `convert_brainmask.py` | FreeSurfer `brain.mgz` / `brainmask.mgz` -> NIfTI, exact voxels and affine | nibabel, numpy |
| `annot_stats.sh` | cortical stats for any fsaverage annotation from an existing subject | fMRIPrep image, license |
| `t1_from_fmriprep.py` | substitute skull-stripped T1 when FreeSurfer did not run (fallback) | nibabel, numpy, image |

## Optional: with the UnifiedNeuroPrep CLI

UnifiedNeuroPrep (`./run.sh` in its repository) runs every step above: per-visit fMRIPrep with BIDS filters, the
pre-flight, FC with the 13 bundled MNI152NLin6Asym atlases, sMRI tables and images, automatic QC, failure triage,
retries and packaging.

```bash
./run.sh doctor                                         # new machine: runtime, images, Python, memory, folders
./run.sh init <work>/project.toml --input <bids> --output <out> [--fs-license <file>] [--image NAME=PATH] --yes
./run.sh inventory <work>/project.toml                  # <out>/metadata/sessions.csv: subjects, sessions, cross/long, phenotype
./run.sh plan <work>/project.toml                       # ready / skipped / blocked per route; <out>/<route>/preflight.tsv
./run.sh run <work>/project.toml --dry-run              # Slurm: job scripts, arrays, sizes, partitions; nothing submitted
./run.sh run <work>/project.toml                        # local: sequential; Slurm: one array per route + a finish job
./run.sh status <work>/project.toml                     # at most every few minutes, never in a loop
./run.sh triage <work>/project.toml                     # failed visits grouped by known cause, fix, retry class, lesson row
./run.sh run <work>/project.toml --retry-failed         # after fixing a user-decision / data cause
./run.sh qc <work>/project.toml                         # <out>/qc_summary.json
./run.sh review <work>/project.toml --modality fmri --target sub-01_ses-1 --decision rerun --note "..." --evidence <path>
./run.sh package <work>/project.toml                    # <out>/packages/<modality>/ + SHA-256 manifest; nothing uploaded
```
`./run.sh all` chains inventory, plan, run, qc and package; `./run.sh web` opens the same steps in a local workbench.
DICOM input: `./run.sh dicom scan|probe|convert|classify|assemble` (review `mapping.tsv`, assemble into a NEW BIDS
folder). `./run.sh images list|fetch <project.toml>` shows / downloads the images of the planned routes (fetch only
after the user agrees, never inside a job). The pre-flight script above is `scripts/check_raw_bids.py`; the CLI's
`plan` runs its own checks and writes `<out>/<route>/preflight.tsv`; `accept_preflight = ["<code>"]` under
`[execution]` processes such visits after review. Never start `run` again because jobs are pending; only a run that
reported units NOT submitted is run again once there is room. With the CLI, FC denoising reads
`DENOISE_CONFOUNDS=none` (or a comma-separated list) for already-cleaned data (`references/fmri_method.md`).

Key `project.toml` settings:

| Key | Use |
| --- | --- |
| `[project] bids, output, modalities` | input, output (outside the input), e.g. `["smri", "fmri"]` |
| `[images] fmriprep` | default `nipreps/fmriprep:25.1.3`; one run per visit |
| `[tools] fs_license` | FreeSurfer license (also used by QSIRecon) |
| `[fmri] task, atlas_dir, atlas_space` | rest label; `atlas_dir = "bundled"` = the 13 included MNI152NLin6Asym atlases; your own: an absolute folder of `atlas-<name>_space-<space>_dseg.nii.gz` with `atlas_space` `MNI152NLin6Asym` or `MNI152NLin2009cAsym` |
| `[execution] max_threads, memory_gb` | only the resources this run really has |
| `[execution] work_dir` | short persistent work path; unset = the plan picks a short temporary one |
| `[execution] fmriprep_args` | replaces the default `--ignore t2w flair --no-submm-recon` |
| `[execution] fmriprep_patches` | `false` runs the image exactly as released (the three fixes in `references/fmriprep_per_visit.md`) |
| `[execution] accept_preflight` | pre-flight ERROR codes to process anyway after review |
| `[slurm]` (+ `[slurm.fmri]`, `[slurm.smri]`) | account, partition, qos, constraint, max_concurrent, max_retries, max_time, max_mem_gb, setup lines; per-route cpus / mem_gb / time; or a reusable cluster profile |
| `[phenotype] file` + `[phenotype.columns]` | sex, diagnosis, age join keys and column names |

On Slurm the CLI submits one array per route with one task per visit (`[execution].backend = "auto"` finds `sbatch`),
and a finish job retries rerun-fixable failures (at most 3 times, using the retry classes above), then runs QC and
packaging. On a cluster, run a local (non-Slurm) CLI inside a batch job with an explicit time limit:
`sbatch --time=<limit> --cpus-per-task=<n> --mem=<m> --wrap "cd <repo> && ./run.sh run <work>/project.toml"`, with
`max_threads = <n>` and `memory_gb` slightly below `<m>`.

Output layout: `<out>/smri/` and `<out>/fmri/` each hold `derivatives/` (fMRIPrep per visit `sub-X/ses-Y/`, reports
`sub-X_ses-Y.html`, FreeSurfer `sourcedata/freesurfer/sub-X_ses-Y/`), `runs/`, `filters/`, `qc/` (run records
`sub-X_ses-Y_<route>.json`, `qc/auto/`), `logs/`, `preflight.tsv`, `left_out.tsv`; sMRI tables and images under
`<out>/smri/features/` (`images/`, `mni/`), listed in `<out>/smri/products.csv`; FC under
`<out>/fmri/connectivity/<subject>/<session>/<atlas>/` with `qc/<visit>_fmri_fc.json`. Project logs:
`<out>/logs/processing_log.md` (read first when asked what happened), `status_report.txt`, `slurm/`. Packages:
`<out>/packages/<route>/<project>_<route>.tar` with `checksums.json`, `verify.py`, `METHODS.md` and provenance
(`./run.sh verify <package>`, `./run.sh methods <package>`, `--shareable` for packages leaving the group).

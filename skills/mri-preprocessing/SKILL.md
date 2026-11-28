---
name: mri-preprocessing
description: Structural MRI and resting-state fMRI preprocessing of a BIDS dataset with the UnifiedNeuroPrep CLI (fMRIPrep + FreeSurfer, 13-atlas ROI time series and functional connectivity, FreeSurfer feature tables, skull-stripped T1, MNI atlas volumes). Use when asked to preprocess, check, resume or rerun sMRI/fMRI; to run a pre-flight check of raw BIDS before fMRIPrep (TR, SliceTiming, field-map links, orientation, intensity scaling, truncated files); to decide what is still missing when some derivatives already exist (own, collaborator or release fMRIPrep, FreeSurfer, ROI/FC); to diagnose fMRIPrep / FreeSurfer failures; or to review sMRI/fMRI QC. Organizing results into subject/visit tables is the mri-data-organization skill; downloads and uploads are the data-transfer skill.
---

# MRI preprocessing with UnifiedNeuroPrep: check first, process only what is missing

Every dataset goes through the same order: ask for the few locations you cannot detect, inventory, pre-flight,
plan, a small pilot, the run, QC evidence, packaging. The CLI (`./run.sh` in the UnifiedNeuroPrep repository) does the
processing; this skill adds the checks and decisions around it. Read the repository's `README.md`, `AGENTS.md`,
`examples/project.toml` and `pipelines/{smri,fmri}/README.md` once per session. For lessons, open `docs/LESSONS_INDEX.md`
first and read only the `docs/LESSONS.md` lines it lists for the tools and topics at hand (installed copies:
`references/repo-lessons-index.md` and `references/repo-lessons.md`, same line numbers).

## Before you start: ask the user

Ask ONLY for what cannot be detected, in one short question block, then write the answers into `project.toml` so that
later runs never ask again:
1. **Input folder**: a BIDS root or a DICOM folder (DICOM goes through `./run.sh dicom ...` first, see below).
2. **Output folder**: must be outside the input tree (and outside the repository).
3. **FreeSurfer license file**, only when sMRI, fMRI, DWI or FLAIR regional analysis is selected
   (free registration: https://surfer.nmr.mgh.harvard.edu/registration.html) -> `[tools].fs_license`.
4. **Container image paths**, only if this machine cannot pull images (offline cluster) -> `[images]`.

Detect, do not ask:
- modalities and sessions: `./run.sh inventory` (`<output>/metadata/sessions.csv`), then set `[project].modalities`;
- fMRI task label: the BIDS `task-` entities (`scripts/check_raw_bids.py --task-types`); ask only if several rest-like
  labels exist (e.g. `rest`, `restpre`, `restfilm`) -> `[fmri].task`;
- container runtime: `docker info` / `apptainer --version` (`[execution].container_runtime = "auto"` decides per image);
- CPU and memory: `nproc`, `/proc/meminfo`, or the current Slurm allocation (`$SLURM_JOB_ID`,
  `scontrol show job $SLURM_JOB_ID`); set `max_threads` / `memory_gb` only to what this run really has;
- Slurm: `command -v sbatch`; on a cluster run the CLI inside a job (below);
- work directory: `./run.sh plan` picks a short temporary work path when the default would trigger FreeSurfer's
  path-length crash; set `[execution].work_dir` to a short persistent path only when work must survive between jobs.
Phenotype table (sex, age, diagnosis): use the BIDS `participants.tsv` / `sessions.tsv` when present; ask only if the
user mentions another file -> `[phenotype].file` and `[phenotype.columns]`.

## Ground rules

- Raw BIDS, DICOM and phenotypes are read only. Repairs (JSON, headers, field-map links) go into a working copy or a
  hard-linked BIDS view where every changed file is a NEW file renamed into place (an in-place edit of a hard link
  changes the raw file too). Keep the originals and a manifest of every change.
- Never move, rename or edit inputs while jobs that read them are queued or running (see `references/lessons.md`).
- Check first, process only what is missing: `run` reuses complete outputs when inputs and settings match; for
  derivatives made elsewhere use `scripts/check_dataset.py` and the decision table below.
- Report blocked routes with the exact reason and log path; continue with the other ready routes.
- Completed execution is not acceptable image quality: a researcher decides accept / rerun / exclude.
- On a shared cluster follow the site's rules: no heavy work on login nodes, every job with an explicit time limit,
  nothing server-like outside a job. Inside an allocation the allocated CPUs and memory are yours.
- Do not download raw data or start a full run without the user's explicit OK (size, time, disk).

## Workflow with the CLI

```bash
cd <UnifiedNeuroPrep repo>
cp examples/project.toml <work dir>/project.toml        # then edit: bids, output, modalities, fs_license, images
./run.sh inventory <work dir>/project.toml              # sessions.csv: subjects, sessions, cross/long, phenotype
python3 <skill>/scripts/check_raw_bids.py <bids> --report <work dir>/preflight.tsv --task-types <work dir>/task_types.tsv
./run.sh plan <work dir>/project.toml                   # ready / skipped / blocked per route, with reasons
./run.sh run <work dir>/project.toml                    # ready routes, sequentially
./run.sh qc <work dir>/project.toml                     # <output>/qc_summary.json
./run.sh review <work dir>/project.toml --modality fmri --target sub-01 --decision rerun --note "..." --evidence <path>
./run.sh package <work dir>/project.toml                # <output>/packages/<modality>/ + SHA-256 manifest; nothing uploaded
```
`./run.sh all` chains inventory, plan, run, qc and package. `./run.sh web` opens the same steps in a local workbench.
DICOM input: `./run.sh dicom scan|probe|convert|classify|assemble ...` (see `./run.sh dicom --help` and `AGENTS.md`):
ask which preprocessing is wanted before converting (`--for`), review `mapping.tsv`, assemble into a NEW BIDS folder.

Key `project.toml` settings (defaults in `examples/project.toml`):

| Key | Use |
| --- | --- |
| `[project] bids, output, modalities` | input, output (outside the input), e.g. `["smri", "fmri"]` |
| `[images] fmriprep` | default `nipreps/fmriprep:25.1.3`; longitudinal subjects run once per visit (below) |
| `[tools] fs_license` | FreeSurfer license, also passed to QSIRecon |
| `[fmri] task, atlas_dir, atlas_space` | rest label; `atlas_dir = "bundled"` = the 13 included MNI152NLin6Asym atlases |
| `[execution] max_threads, memory_gb` | only the resources this run really has |
| `[execution] work_dir` | short persistent work path (FreeSurfer path-length limit, reuse between jobs) |
| `[execution] fmriprep_args` | replaces the default `--ignore t2w flair --no-submm-recon` |
| `[execution] fmriprep_patches` | `false` runs the image exactly as released (see `pipelines/fmri/README.md`) |
| `[phenotype] file` + `[phenotype.columns]` | sex, diagnosis, age join keys and column names |

On a Slurm cluster, run the CLI inside a batch job with an explicit time limit and give it the allocation:
`sbatch --time=<limit> --cpus-per-task=<n> --mem=<m> --wrap "cd <repo> && ./run.sh run <work dir>/project.toml"`,
with `max_threads = <n>` and `memory_gb` slightly below `<m>`. Measured needs: per-session fMRIPrep with FreeSurfer
and BOLD took 3-5 h (mean 4.4 h, max 12.9 h) at 8 CPUs, peak RSS ~22 GB; ask for about 2 x the longest measured task
and 1.5 x the peak memory + 2 GB, not much more (oversized requests wait longer on busy queues). On a Slurm cluster the
CLI submits one job per subject and visit by itself (`[execution].backend = "auto"`), retries only failures a rerun
can fix, and runs QC and packaging at the end; elsewhere it processes the project sequentially. Never start a second
run of the same project by hand while its jobs are queued (`./run.sh status project.toml` shows them). Preview the
jobs first with `./run.sh run project.toml --dry-run` (scripts, arrays, sizes, partitions, dependencies; nothing
submitted); keep the site's account, partitions, QOS, constraint and setup lines in a cluster profile
(`examples/cluster-profiles.toml`), and let `./run.sh doctor project.toml` check them.

## Pilot first on new or unusual data

Before the full run, process 1-3 sessions chosen to cover the risks: most T1w images, longest BOLD run, two visits of
one subject, with and without field maps, an anatomy-only session. Make a BIDS view with just those sessions and a
separate pilot `project.toml`/output. A pilot is worth it for: hand-written or missing sidecars, new scanners or
protocols, field maps the tools have not seen in your hands, `header_tr_differs` or field-map warnings in the
pre-flight. Routine warnings (no SliceTiming, several T1w, short runs) do not need one. When the finished pilot
sessions look right, start the full run with resources measured from them (time 2 x the longest, memory 1.5 x peak
+ 2 GB) instead of waiting for every pilot session.
Pilot checks, all derived from the raw sidecars: volume count and TR per run, slice-timing correction applied when
SliceTiming exists, SDC applied when a linked field map exists (and the field-map range plausible), phase-encoding
direction in the fMRIPrep summary matching `PhaseEncodingDirection`, BBR not fallen back, BOLD/T1w mask overlap, the
number of T1w fMRIPrep used vs the T1w the BIDS view selects, ROI/FC rows per run.

## Pre-flight: resolve every ERROR, decide every WARN

`scripts/check_raw_bids.py` (standard library; `--gzip-test` reads every file, run it in a job) complements the
plan's own checks. The full code list is in the script header; the most important ones:

| Finding | Action |
| --- | --- |
| `no_tr`, `tr_invalid`, `header_tr_differs` | decide the true TR (protocol, volumes x TR = scan length, other sessions of the subject); a dataset-level `task-rest_bold.json` may supply it; ask when sources disagree |
| `no_slicetiming` | accept "no slice-timing correction" for the affected runs and report it; never invent values |
| `slicetiming_length/range/invalid` | repair from the same protocol only (same acquisition, slice count, TR, and the valid runs agree); keep originals |
| `run_too_short` (< 34 volumes), `too_few_slices` | leave the run out with a recorded reason; the session's other runs continue |
| `near_min_volumes` (34-39) | after non-steady-state removal fewer than 34 may remain: plan to leave the run out |
| `no_orientation` | determine orientation (left-right only against a same-subject image with a valid header), write header-fixed copies, or leave out; never guess |
| `voxel_size_vs_sidecar` (ERROR), `sidecar_slice_mismatch`, `voxel_smaller_than_sidecar`, `fov_too_large` | measure the head on a picture; when the header is wrong write a header-fixed copy (voxel data unchanged) in the working view and rerun from scratch without reusing FreeSurfer made from the stretched image; when the sidecar is wrong note it; or leave the image out |
| `negative_intensity` | missing intercept: `scripts/fix_nifti_intercept.py --from-preflight <report> --apply` on the working copy, then rerun any session that already ran |
| `fmap_not_linked`, `intendedfor_missing_target` | repair `IntendedFor` in the working view; harmless only when the named run was deliberately not downloaded |
| `json_invalid` | write a valid copy into the working view |
| `task_type_unclear` | ask; record rest / task / exclude with `source=person` in the task-types table |
| `t2w_would_be_used`, `flair_would_be_used` | keep the default `--ignore t2w flair` (T2w/FLAIR present at only some visits changes surfaces) |
| `multiple_t1w` | all T1w of a session are averaged by fMRIPrep; decide whether that is wanted |
| `.nii` (uncompressed) inputs | some tools look for `.nii.gz` only; check both extensions are found |
Rerun the pre-flight after every fix. Inputs must be final before the first job starts.

## What already exists: decide per session

Run `scripts/check_dataset.py --raw-bids <bids> --fmriprep <deriv> --freesurfer <dirs> --roi-dir <fc> ...` (file
names only, seconds) and open any delivered result before counting it as "exists" (shape, labels, atlas, ROI order,
time x ROI axis, subject/session/run identity).

| Session has | fMRI | sMRI |
| --- | --- | --- |
| ROI/FC for all wanted atlases, made with the same method | skip | - |
| fMRIPrep BOLD in the atlas space at 2 mm + confounds, no ROI/FC | FC step only (see below) | - |
| fMRIPrep BOLD only in MNI152NLin2009cAsym | convert (see below) or rerun | - |
| fMRIPrep BOLD only in native/T1w space or another template | rerun fMRIPrep | - |
| raw BOLD only | run fMRI route | from the same run |
| FreeSurfer per session, really finished | - | export T1 / tables only |
| fMRIPrep anatomy without FreeSurfer (`--fs-no-reconall`) | - | preferred: rerun with FreeSurfer; fallback only on request: `scripts/t1_from_fmriprep.py` (no thickness/area/aseg) |
| one FreeSurfer per subject (visits averaged) | - | rerun per visit for trajectories |
| no BOLD anywhere | report missing; do not download or preprocess unless asked | |
"Really finished" FreeSurfer: no `scripts/recon-all.error`, a normal done summary in `recon-all.log`, `aparc+aseg.mgz`
and the expected stats files (19 with BA_exvivo). `recon-all.done` alone is not success: FreeSurfer writes it on failure
too, and earlier recon-all calls inside fMRIPrep leave one behind.
Tables shipped with a dataset (other FreeSurfer versions, e.g. 5.3 or 6.0) stay as delivered: never mix them with your
FreeSurfer 7.x values in one trajectory.

## Anatomy rules

- **One anatomy per visit.** fMRIPrep run once per subject averages the T1w of ALL visits into one template, which
  removes within-person change. UnifiedNeuroPrep therefore runs fMRIPrep once per visit (a BIDS filter selects that
  session), so every visit gets its own anatomy and FreeSurfer subject `sub-X_ses-Y`; this works with the default
  fMRIPrep 25.1.3. Do not switch to one run per subject for longitudinal data. Averaging several T1w of the SAME
  session is acceptable.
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

Never point the FC step at someone else's folder unchecked. First `scripts/check_inputs.py <their fmriprep>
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

## fMRI FC (bundled method, summary)

fMRIPrep `MNI152NLin6Asym:res-2` BOLD -> drop leading non-steady-state volumes -> regress 21 confounds (`csf`,
`white_matter`, `framewise_displacement`, `t_comp_cor_00-02`, `a_comp_cor_00-05`, `cosine00-02`, 6 motion) -> linear
detrend -> Butterworth band-pass 0.01-0.1 Hz with the sidecar TR -> z-score per ROI -> mean per atlas label ->
Pearson FC, diagonal 0, no Fisher z, no GSR, no scrubbing, no smoothing. An ROI without usable signal gives a missing
(NaN) row and column, never zeros. Outputs: `<output>/fmri/connectivity/<subject>/<Atlas>/`. Details, atlas table,
version traps and other scripts that look similar but are not this method: `references/fmri_method.md`.

Runs are never merged by default: each run keeps its own ROI series and FC with run_id, volumes, TR and mean FD.
Merging (which runs, motion threshold, runs with different acquisitions or TR, matched length across datasets) is an
analysis decision for the researcher; once decided, `scripts/merge_runs_fc.py` concatenates the z-scored runs and
recomputes FC, with a manifest of runs used and excluded. Never concatenate runs with different TR.

## sMRI outputs

The skull-stripped T1 is FreeSurfer's `brain.mgz` exported to NIfTI without resampling (`<output>/smri/features/images/`;
`scripts/convert_brainmask.py --name brain` for other FreeSurfer folders). Region tables come from FreeSurfer
`stats/` (`<output>/smri/features/`); atlases recon-all does not compute (Schaefer2018 surface parcels or any fsaverage
annotation) come from the existing subject dir with `scripts/annot_stats.sh`, no rerun. How these images are made,
which table holds what, and naming: `references/smri_outputs.md`.

## QC review

`./run.sh qc` indexes run records, metrics, figures and native reports in `<output>/qc_summary.json`
(`routes[].review_items`, `review_flag_counts`). For a whole finished dataset (worksheet, picture budget,
recorded verdicts, array checks) follow the qc-review skill. In short:
1. Numbers first: count flags per rule across sessions. If one rule flags most sessions, inspect the rule or its input
   table before looking at images (a misfiring rule, not a bad dataset).
2. Validity rules (crash, missing output, wrong orientation) hold for every dataset. Number thresholds (outliers) are
   recalibrated once on the first dataset of a new kind (aging, clinical, children, multiband, partial field of view)
   or when one flags more than ~10 % of a dataset; a flag needs a dataset outlier AND an anatomical floor.
3. Picture budget: a few dozen figures per dataset at most. View only outliers plus a few typical cases; for
   motion-only flags, sample ~20 stratified by mean/max FD first. Registration fallback whose white-matter border does
   not follow the EPI -> rerun that session with `--bold2anat-init header` (a one-session BIDS view and project whose
   `fmriprep_args` add the flag to the defaults), reusing that session's own FreeSurfer.
4. Record which conclusions come from images and which from numbers, cite every viewed path, and record the decision
   with `./run.sh review`. Never exclude on your own; processed data are never deleted from the package.
Before sending images to an API model, tell the user it may cost many tokens and needs their explicit selection.

## Failures and reruns

Start with `./run.sh triage project.toml` (`--json` for scripts): it groups failed visits by known cause from the
failure-signature catalog (`src/unifiedneuroprep/data/failure_signatures.toml`), each with the recommended fix, the
retry class and the matching `docs/LESSONS.md` row. On Slurm the finish job already follows the retry class: `retry`,
`retry-clean`, `retry-with-more-memory` and `retry-with-more-time` are resubmitted automatically (at most 3 times),
`do-not-retry-data-problem` and `user-decision` are left out with the cause and the fix until the cause is fixed and
`./run.sh run project.toml --retry-failed` runs. An `unclassified` group means no signature matched: read the log
(`python -m unifiedneuroprep.triage --log <file>` matches one log by hand). When you solve a new kind of failure with a
recognisable message, add a lesson row and a catalog row with a test example.
Read `references/lessons.md` (and `docs/LESSONS.md`) before recommending any rerun, exclusion or fix; name the lesson
you follow or say "no earlier case". Recommend ONE action with the evidence and the command, not a list of options.
- Exclude only for data-caused failures (truncated/empty file, < 34 volumes, a BOLD reference that blows up, a
  FreeSurfer topology failure on a bad T1w -> needs review). Timeouts, slow nodes, preemption, hangs and OOM are
  infrastructure: fix resources or cache and retry until done. Write the cause category next to every exclusion.
- A session failing because of one run: process the good runs, record the failed run (sub, ses, run, reason,
  evidence, date, decided by), decide on it later. Never move or rename the run's files to leave it out; use a BIDS
  view without it.
- Before cleaning a failed session, salvage complete valid runs from earlier attempts.
- Keep one processing report per dataset that opens with "what you still have to check" (needs-review sessions,
  open decisions) and a plain-language log of what was done to the data.

## Scripts (`scripts/`)

| Script | Purpose | Needs |
| --- | --- | --- |
| `check_raw_bids.py` | raw BIDS pre-flight (codes above) | stdlib; `task_types.py`, `nifti_intensity.py`, `nifti_geometry.py` |
| `task_types.py` | rest / task / exclude / unclear per task label | stdlib |
| `nifti_intensity.py`, `fix_nifti_intercept.py` | detect / repair a missing intensity intercept (working copy only) | stdlib |
| `nifti_geometry.py` | header voxel size vs sidecar SliceThickness / SpacingBetweenSlices (stretched-head check) | stdlib |
| `check_dataset.py` | which sessions already have fMRIPrep, FreeSurfer, ROI/FC, T1, tables | stdlib |
| `check_inputs.py` | fMRIPrep outputs before FC: space, grid, TR, confounds, gzip | nibabel, numpy |
| `merge_runs_fc.py` | merge runs per session once a rule is decided | numpy, pandas, scipy |
| `convert_brainmask.py` | FreeSurfer `brain.mgz` / `brainmask.mgz` -> NIfTI, exact voxels and affine | nibabel, numpy |
| `annot_stats.sh` | cortical stats for any fsaverage annotation from an existing subject | fMRIPrep image, license |
| `t1_from_fmriprep.py` | substitute skull-stripped T1 when FreeSurfer did not run (fallback) | nibabel, numpy, image |

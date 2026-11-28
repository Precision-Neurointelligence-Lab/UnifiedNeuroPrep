# Lessons for sMRI / fMRI preprocessing (any dataset)

Failure patterns seen in real data and what to do about them. Read the matching section before recommending a rerun,
exclusion or fix. `references/lessons.md` (found by topic via `references/lessons-index.md`) has the reviewer-facing summary; this
file adds operational detail. Datasets are not named.

## Before fMRIPrep

- **Settle inputs and metadata completely first.** fMRIPrep reads them when a job starts, so a later fix only reaches
  jobs that have not started; every session that started before the change must be cleaned and rerun from scratch.
  A session is contaminated when any of its fMRIPrep attempts started before the change (log folder names carry the
  start time `YYYYMMDD-HHMMSS_*`).
- **Repairing metadata**: copy a value only from the same protocol (acquisition, slice count, TR) and only when the
  valid runs agree (in one dataset 97 % of runs shared one SliceTiming array; the other valid variants differed by
  <= 2.5 ms with the same slice order). Keep the originals (e.g. under `sourcedata/` of the working copy) and a
  manifest. If no valid run documents the value, do not invent it: accept the consequence (e.g. no slice-timing
  correction for the whole dataset) and report it.
- **A dataset-level sidecar** (`task-rest_bold.json`) is valid BIDS inheritance; use it to supply a missing TR.
- **TR**: the band-pass is defined in Hz but works on samples, so it needs the TR. Real band = nominal band x TR
  used / true TR: a TR too large pushes the band up (2 x TR -> 0.02-0.2 Hz, and above Nyquist a filter may silently
  drop the low-pass), too small pushes it down (0.75 x -> 0.0075-0.075 Hz). FC from such runs is not comparable. The
  NIfTI header (pixdim[4]) is written by the DICOM converter and is sometimes wrong (one dataset: 1.0 s in about half
  of the headers, true 2.0 s; another: 6.02 / 2.25 s in a few dozen runs of one site, true 3 s); the JSON
  `RepetitionTime` comes from the DICOM tag. fMRIPrep uses the JSON TR but its output NIfTI keeps the raw pixdim[4],
  so any FC code must read the sidecar. When header and JSON disagree, or the JSON is missing too, decide with the
  protocol, volumes x TR = scan length and the same subject's other sessions; ask when they still disagree. A wrong TR
  in the raw JSON must be corrected in the working copy before a rerun.
- **SliceTiming** with the wrong length (mixed between acquisitions of the same session), values beyond TR, or
  milliseconds instead of seconds: repair from the protocol array of the same acquisition; a dataset that ships no
  SliceTiming at all gets no slice-timing correction (consistent within the dataset; reported).
- **Field maps**: keep only field maps whose `IntendedFor` names a BOLD image of the SAME session. Seen in releases:
  targets that were the BOLD `.json` or a DWI, and field maps of one visit that named another visit's copies; all of
  these silently gave no SDC. A single reverse-PE EPI field map plus the BOLD itself works (sdcflows PEPOLAR).
  `B0FieldIdentifier` / `B0FieldSource` links are fine; `B0FieldSource` may sit in a dataset-level task JSON. Two
  silent traps: one `B0FieldIdentifier` for every session of a subject (sdcflows looks identifiers up over all
  sessions and pools their images into one field map: pre-flight `fmap_cross_session`), and an `IntendedFor` link in
  a subject whose other field maps carry identifiers (never reached: `fmap_intendedfor_ignored`). A linked estimator
  with one phase-encoding direction only gives no SDC either (`fmap_same_pe_as_bold`).
- **SDC is decided per site before processing** (`sdc_plan.tsv`): a corrected and an uncorrected visit are not
  comparable (in the source pipeline's test of the same scans with and without SDC the bias was 0.17 of the true
  longitudinal change, RMS; limbic 0.29), and a covariate does not remove it. Default: SDC wherever the data allow,
  one subject one way (a subject with a visit without a usable field map has no visit with SDC). Running a whole
  site without SDC because a few subjects lack a field map made almost all of its data worse in a 3-site
  longitudinal dataset, so it is only recommended (from 50 % of the site's visits without a source) and chosen by a
  person (`sdc_site_nosdc`). Field-map-less SyN gave no gain in edge alignment for fMRI: not a remedy.
- **Single-visit datasets given a `ses-01` view**: rewrite `IntendedFor` to the view's names when building the view.
  Plain hard links of the field-map JSONs left 140 of 144 sessions of one dataset without SDC, caught only by QC.
- **A reverse phase-encoding reference saved as a short "rest" run** is a field map, not a run; check purpose and
  metadata before processing it as BOLD.
- **Uncompressed `.nii`** inputs were silently treated as "no T1w" by a session lister that looked for `.nii.gz` only.
- **Truncated or empty files at the source** (`gzip -t` fails): record them as source defects and exclude; do not
  re-download forever.
- **No orientation in the header** (qform_code = sform_code = 0; seen for all T1w of one older scanner in one
  dataset, stored sagittally): read with the default orientation the head is turned by 90 degrees. FreeSurfer stopped
  at the Talairach check for about half of them and "succeeded" on the wrong orientation for the rest. Never use
  `-notal-check`, never exclude only the failures. Decide left-right against the same subject's image with a valid
  header (register both mirror candidates rigidly; the better one wins), write header-fixed copies (voxel bytes
  unchanged), rerun every started session. nibabel trap when patching headers: `nib.load(f).header` has vox_offset 0
  and NaN scaling, so write the file's own 348 header bytes (`Nifti1Header.from_fileobj`) and compare voxel values.
- **Wrong orientation** (valid qform/sform codes, axes do not match the anatomy; one visit turned ~90 degrees, the
  subject's other visits fine): the pre-flight passes, recon-all stops at Talairach. Screen the study with
  `scripts/orientation_screen.py` (a filter: neck/large FOV and tilt give margins up to ~0.15 on correct images; no
  left-right), fix with `scripts/fix_t1w_orientation.py <moving> <same-subject reference> <work> <out> --top 4`:
  same-handedness candidates converge to the same r, so the left-right decision compares with the best mirror
  (gap >= 0.05, r >= 0.9) and the smallest rotation wins among ties. Header-fixed copy in the working view, rerun.
- **Negative intensities** (missing `scl_inter`): `scripts/fix_nifti_intercept.py`; sessions that ran on the shifted
  image must be rerun even if they finished.
- **Tiny obliquity** (~0.005 degrees in the raw affine) caused fMRIPrep 25.1.3's spline-grid error in 1 of ~150
  sessions; a header-only deoblique of the working copy fixed it (LAS->RAS reorientation did not).
- **Long subject or session labels** make FreeSurfer `mris_expand` crash with "buffer overflow" once the midthickness
  path in the work dir passes ~210 characters (every task fails after recon-all). The plan picks a short work dir
  automatically; with your own `work_dir`, keep it short.
- **BIDS filter values must be strings** in fMRIPrep 25.1.3: `"run": [2]` raises `TypeError: argument of type 'int'
  is not iterable` before anything starts; write `"run": ["2"]`.
- **fMRIPrep 25.2 with a session in a custom BIDS filter** stopped every task with sdcflows "Filters include session,
  but session is already defined"; drop `session` from the `fmap` filter for >= 25.2.
- **Task or rest?** Decide per task label before the first job (`task_types.py`). A label such as `restfilm` (a movie
  played by mistake) or `rs` needs a person's decision. Run-level errors of task runs never leave a session's rest
  runs out.

## fMRIPrep behaviour that is easy to miss

- Runs are never merged: each BOLD run is preprocessed on its own against the session's anatomy.
- It counts the sessions of the whole raw tree, even with a BIDS filter. Subjects with many sessions get split
  reports (`sub-X_anat.html` + `sub-X_ses-Y_func.html`) instead of `sub-X.html`: success = exit 0 and either form.
- A failing BOLD node (e.g. 3dTshift on bad SliceTiming) does not stop the anatomy: the job fails only at the end,
  hours later.
- An exit code 0 does not prove completion: check crash files of this attempt and every required output.
- Requeued or resumed jobs reuse the work dir and nipype re-checks the inputs of cached nodes: moving or renaming any
  input it indexed (even one it would never use, such as a 3 mm FLAIR) crashes the restart (`TraitError ... existing
  file`). A job already using a T2w continues with `-T2pial`.
- Every T1w given to one run is registered to the first (lexicographic) and averaged (`mri_robust_template`).
- aCompCor column names changed meaning across releases (`references/fmri_method.md`).

## Running at scale on a batch scheduler

- **Preemption is normal** on preemptible partitions (`--requeue`); it needs no record. Make every post-processing
  step idempotent: write `.part` then rename, write the done marker before deleting temporary folders, skip finished
  items.
- **Preemption during recon-all's first import** leaves a subject dir without `mri/orig/001.mgz`; the restart fails
  ("no run data found"). Remove such a dir before resuming.
- **Preemption while writing a volume** (`rawavg.mgz` 0 bytes, `orig.mgz` ending mid-volume): the resumed recon-all
  trusts the file and stops in autorecon1 (`mghRead ... read error`). Test every `.mgz` in `mri/` with `gzip -t` at
  task start and delete broken ones.
- **Preemption while fMRIPrep writes its own outputs** (a transform `.h5` cut at 60-84 of 90 MB, an MSM sphere `.gii`
  that was not valid XML): fMRIPrep >= 24 reuses the "fit" outputs it finds in the output folder, so the requeued run
  took the broken file and ended with report errors ("file not found", missing figures) that looked like a file-system
  incident. Before resuming or packaging a run that was preempted or requeued, run `scripts/check_partial_files.py`
  over its outputs (not `sourcedata/`); a broken file = remove it and rerun (FreeSurfer is reused when its files pass).
- **fsaverage copy**: fMRIPrep copies `fsaverage` (312 files, 481 MB) into the subjects dir on first use and later only
  checks that the folder exists; an interrupted copy makes recon-all fail hours later in `parcstats` ("could not read
  fsaverage/surf/?h.sphere.reg"). Seed a complete copy yourself (copy to `.part`, write a completion marker, rename)
  and delete any fsaverage without the marker.
- **BA_exvivo after preemption**: a preemption during recon-all's `-balabels` left one hemisphere's BA_exvivo labels
  and stats incomplete (17-18 stats files) while the report said "No errors"; aseg/aparc were fine. Rerun only
  `recon-all -balabels -hemi <h>` in a copy of the subject and check 28 labels, 2 annotations, 19 stats files.
- **Batch scripts are copied at submission**: an edit reaches only later submissions. Keep logic in an external script
  the job calls, and keep a finish pass for runs that completed under an older script.
- **Never overwrite a script in place that running jobs execute** (`cp` onto it, `sed -i`): bash reads scripts piece
  by piece and hits the new text at the old offset (`unexpected EOF`). Install with `cp f f.new && mv -f f.new f`.
- **Never run one session twice at the same time**: two tasks share output and work dirs and destroy each other's
  results. Before any resubmission, check the queue and remove the sessions from queued lists.
- **Size requests from measurements**: time 2 x the longest finished task, memory 1.5 x peak RSS + 2 GB. Identical
  8 CPU / 64 GB tasks with a 24 h limit started within the hour on a busy queue; with 36 h they did not start at all.
- **Chunks chained with dependencies** wait for the slowest task of the previous chunk: the queue ran dry for hours
  while a dozen stragglers finished. Submit everything that fits under the job limits at once, or keep the queue deep.
- **Large cancels** (`scancel` of thousands of pending tasks) can be rate limited and only partly applied: check with
  `sacct` what really happened.
- **Slow nodes**: one node class ran about 2 x slower and produced all the time-outs of one large run. Steer with a
  `--constraint` allow list of node features where the site allows it (excluding nodes may be unsupported); do not
  invent node names.
- **Thread oversubscription**: sMRIPrep 0.18 runs `mris_expand` with 1.5 x the booked threads (sites may warn about
  more processes than cores); cap the thread count to the booked threads (UnifiedNeuroPrep mounts such a fix for 25.1.3 / 25.2.7; see
  `references/fmriprep_per_visit.md`).
- **`srun` on a shared node without `-n 1`** launched a script twice in parallel (both copies wrote the same files);
  check the step's task count right after start.
- **Never pipe an environment-module command** (`ml <name> | tail`): it runs in a subshell and loads nothing.
- **Stalled tasks**: compare elapsed time with progress (log modification time, log lines); sort elapsed times
  numerically, not as text ("8:51:56" sorts after "23:24:21" as text). Four tasks on one node once ran 23 h with
  ~2 h of progress: cancel, clean their partial outputs, rerun, and give the user a short note for the site's support
  (node, job ids, times).
- **A dependency added later with `scontrol update`** was silently ignored once: cancel and resubmit the waiting job
  with the full dependency list, then verify it.

## When jobs fail

- **Read the task log and the crash file** (`<fmriprep>/sub-X/log/<run>/crash-*.txt`) before any rerun; a wrapper's own
  success check can mislabel a finished run as failed.
- **Retry once, then exclude, only when the data is the cause** (truncated or empty file, < 34 volumes, BOLD reference
  blowing up to inf -> bet2 segfault every time, FreeSurfer topology failure on a bad T1w). Everything infrastructural
  (timeout, slow node, preemption, hang, OOM from a lowered request, I/O errors such as "Input/output error",
  "Stale file handle", "Transport endpoint is not connected") is retried, after dropping the work dir for I/O errors,
  until the session is done. Write the cause category next to every exclusion.
- **Time limit about to be hit on a slow node**: a running job's limit usually cannot be extended; queue a conditional
  retry with a longer limit (`--dependency=afternotok:<job>` with `--kill-on-invalid-dep=yes`) after confirming it
  is slow, not hung (the FreeSurfer step at ~100 % CPU and `recon-all.log` advancing).
- **fMRIPrep idle with no child process** (python alive, CPU time barely moving, log silent > 30 min): a corrupt nipype
  cache from a cancelled or preempted attempt. The log shows `EOFError: Ran out of input` or `FileNotFoundError:
  .../result_<node>.pklz` raised inside the MultiProc callback; the scheduler then waits forever (one task hung 17 h,
  and again on resume). Find empty results with `find <work>/<subject> -name 'result_*.pklz' -size 0`, cancel the
  task, move that run's `bold_..._wf` work folder aside (keep FreeSurfer and the other runs' caches) and resume.
- **Topology repair (`mris_fix_topology`) running for many hours** = usually a bad T1w: keep the outputs for QC and
  mark the session for review; a rerun with the same fixed seed hangs the same way.
- **One run makes a session fail**: process the other runs (BIDS view without the run, never by moving files),
  record the dropped run (sub, ses, run, reason, evidence, date, decided by); reports, completion checks and data
  organization must read that record. Example: fMRIPrep's bias-corrected BOLD reference blew up to inf on three runs
  and bet2 segfaulted every time while the raw BOLD was intact; anatomy and the other runs were kept.
- **Salvage before cleaning**: list the session's finished outputs (`*_desc-preproc_bold.nii.gz` + confounds,
  FreeSurfer) and copy every complete, valid run aside before deleting anything; delete only what is invalid. A
  blanket clean once destroyed three runs an earlier attempt had completed.
- **Report-only crash `KeyError: <Axes: >`** in `sdc_report` / `epi_t1_report` (repeats on every rerun): nireports
  pushes voxel-axis cuts through an oblique BOLD affine. Data outputs are complete; UnifiedNeuroPrep mounts the fix for
  25.1.3 so a plain resume finishes.
- **Keep a rerun registry**: one row per session and problem with category, cause, action, status and evidence log,
  rebuilt from the scheduler accounting, the logs and the output folders. Cancelled tasks never appear as failures in
  accounting: add them by hand.

## QC patterns

- **Field map applied in the wrong place**: sdcflows' field-map brain mask can be degenerate (1-2 voxels or the whole
  image, mostly older adults with SE-EPI field maps); the BOLD reference -> field map registration is then 5-40 mm off
  while every other number looks normal. UnifiedNeuroPrep mounts a mask fix for 25.1.3 and its fMRI QC scores SDC
  alignment; review flagged runs visually. A clearly wrong session can get one second attempt with the other
  `IntendedFor` field map, else the same field maps and a new `--random-seed`; keep the better attempt and record it.
  Never switch off field maps automatically.
- **BOLD mask Dice low across most runs** while the reference aligns: check anatomical coverage and the size ratio
  before calling it a registration failure (an oversized mask is not a misregistration).
- **Motion**: report mean and maximum FD; corrupt frames (max FD > 50 mm) and sustained high motion (mean FD > 0.8 and
  > 50 % of frames above 0.5 mm) are worth a dataset note. Multiband data at short TR show respiration-driven
  pseudo-motion (one dataset at TR 0.8 s: median FD 0.185 mm, IQR 0.13-0.27): do not apply a threshold tuned on
  TR 2-3 s data without deciding it with the researcher, and never generalize from a few test runs.
- **Low-contrast or motion-degraded T1w** can produce plausible tables: inspect white-matter boundaries and surfaces.
- **Atrophy, large ventricles, lesions, partial field of view** move numbers out of the dataset range without a
  processing error: the image decides.
- **"Empty" ROIs** (no BOLD signal outside the brain mask, typically small or edge atlases such as Power264 spheres
  and the finest Schaefer parcels): NaN rows and columns in FC; tell users of those atlases to handle NaN.
